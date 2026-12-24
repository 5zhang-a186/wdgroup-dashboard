"""人工数据导入：把“系统后台产生的数据”与“人工填报的数据”合并进同一套事实表。

设计要点（对应需求文档“数据来源”一节）：
1. 同一门店同一天（或同一月）同一指标，以“主键覆盖”方式合并：人工导入的行会覆盖旧值。
   因为页面所有指标都从事实表聚合，所以导入后不需要单独重算，刷新页面数字自动更新——
   这就是“导入后与后台数据综合计算”的机制。
2. 每类数据一个固定模板（列名固定），模板里带示例行，用户可以下载后照着填。
3. 导入分两步：先“校验预览”（不落库，返回逐行错误），确认无误再“提交入库”（落库并记批次）。
   避免填错一格污染整批数据。
4. 所有导入都是 upsert 语义（有则更新、无则新增），并在 app_import_batch 留批次记录，
   记录操作人、文件名、成功/失败行数、前若干条错误。
5. 权限：只有市场部、财务、管理员可以导入；门店店长/区域等只读角色不允许。
6. 口径维护：导入的列与事实表字段一一对应，不做任何隐式换算（例如百分比必须填 0-100 的数字，
   而不是 0.85），避免“填 85 还是 0.85”的歧义。
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.deps import UserContext
from app.models.app_meta import AppImportBatch, MetaDataFreshness
from app.models.dim import DimBrand, DimItem, DimPlatform, DimStore
from app.models.fact import (
    FactBudgetMonthly,
    FactDeliveryDaily,
    FactDeliverySettleMonthly,
    FactItemSalesDaily,
    FactMemberDaily,
    FactMemberKeyMonthly,
    FactMemberTxnDaily,
    FactReviewSnapshot,
    FactSalesDaily,
    FactWechatSnapshot,
)



@dataclass(slots=True)
class Column:
    """模板列定义。

    derived=True 表示该列不是用户必填项，而是由系统按 formula 计算得出的派生字段：
    文件里可以不填（甚至整列不出现），校验/入库时统一重算并覆盖旧值。
    这样避免让用户手填“实收”这类由其他列算出来的值，也杜绝“手填值与公式对不上”。

    aliases 是外部系统导出文件的常见同义列名。业务上“店铺ID”和“门店ID”是同一个东西，
    只是各系统叫法不同；若按列名精确匹配，用户必须先把表头改成我们的叫法才能导入，
    这是纯粹的人为障碍。这里把已知同义列名登记下来，导入时自动识别。

    注意：别名只解决“列名不同”，不改变语义。因此严禁把语义不同的列放进别名，
    例如“实收金额”不能当作“流水”（实收已扣优惠），否则会静默算错金额。
    """

    key: str          # CSV 表头（同时是字段中文名，便于人工填写）
    field: str        # 对应 ORM 字段名
    required: bool = True
    kind: str = "str"  # str / date / month / int / float
    derived: bool = False   # 是否由系统计算得出（用户可不填）
    formula: str = ""       # 派生公式的展示文案，如“流水 − 优惠金额”
    aliases: tuple[str, ...] = ()  # 外部系统常见同义列名


@dataclass(slots=True)
class Template:
    """一个导入模板：表名、模板名、列定义、说明。"""

    code: str
    name: str
    description: str
    columns: list[Column]
    sample: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------- 模板定义
# 表头使用中文，降低人工填报成本；导入时按表头名称匹配，列顺序可以不同。

# 外部系统对门店主键的叫法很不统一，但业务含义完全相同，统一登记在这里避免各模板重复维护。
STORE_ID_ALIASES = (
    "店铺ID", "门店编号", "店铺编号", "门店编码", "店铺编码", "门店代码", "店号",
    "store_id", "storeid",
)
MONTH_ALIASES = ("月度", "账期")
BIZ_DATE_ALIASES = ("营业日期", "交易日期", "业务日期", "销售日期", "业务发生日期")
PLATFORM_ID_ALIASES = ("平台", "外卖平台", "平台编码")
# 会员等级取值（与 FactMemberTxnDaily.level 一致），导入「会员消费明细」与「重点账户」时校验
MEMBER_LEVELS = ("普通", "银卡", "金卡", "黑金")

TEMPLATES: dict[str, Template] = {
    "budget": Template(
        code="budget",
        name="月度预算（财务下发）",
        description="按门店×月导入预算金额。预算口径统一为实收（net_amount），与看板“预算完成率”同源。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("预算金额", "budget_amount", kind="float",
                   aliases=("预算", "预算额", "月度预算", "月预算")),
        ],
        sample=[
            {"门店ID": "17977203", "月份": "2026-12", "预算金额": "520000"},
            {"门店ID": "62474635", "月份": "2026-12", "预算金额": "480000"},
        ],
    ),
    "sales_patch": Template(
        code="sales_patch",
        name="营业数据补录（按门店×日）",
        description="补录/修正某天某店的流水、优惠、客流、订单数。实收 = 流水 − 优惠金额，由系统自动计算，"
                    "文件里不用填（即使填了也会按公式重算覆盖）。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("日期", "biz_date", kind="date", aliases=BIZ_DATE_ALIASES),
            Column("流水", "gross_amount", kind="float",
                   aliases=("流水金额", "营业额", "销售金额", "销售额", "流水额", "营业收入")),
            Column("优惠金额", "discount_amount", kind="float",
                   aliases=("优惠", "优惠额", "折扣金额", "折扣额", "让利金额")),
            Column("实收", "net_amount", kind="float", derived=True, formula="流水 − 优惠金额"),
            Column("客流", "guest_count", kind="int",
                   aliases=("客流量", "客流数", "客流量数", "就餐人数", "用餐人数", "人数")),
            Column("订单数", "order_count", kind="int",
                   aliases=("账单数", "单据数", "结账单数", "单量", "单数", "订单量",
                            "订单笔数", "交易笔数", "小票数", "交易量")),
        ],
        sample=[
            {"门店ID": "97251469", "日期": "2026-12-18", "流水": "38600", "优惠金额": "5200",
             "实收": "", "客流": "412", "订单数": "268"},
        ],
    ),
    "delivery_cost": Template(
        code="delivery_cost",
        name="外卖成本与费用（按门店×平台×日）",
        description="导入外卖成本（食材、包装）与结算费用（佣金、配送费）。佣金/配送费留空表示尚未结算，"
                    "不计入贡献率分母；成本覆盖率由导入行自动按日汇总。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("平台ID", "platform_id", aliases=PLATFORM_ID_ALIASES),
            Column("日期", "biz_date", kind="date", aliases=BIZ_DATE_ALIASES),
            Column("食材成本", "food_cost", kind="float", aliases=("食材", "原料成本", "食材费")),
            Column("包装成本", "pack_cost", kind="float", aliases=("包装", "包装费")),
            Column("佣金", "commission", kind="float", required=False, aliases=("平台佣金", "佣金金额")),
            Column("配送费", "ship_fee", kind="float", required=False, aliases=("商家配送费", "配送成本")),
        ],
        sample=[
            {"门店ID": "17977203", "平台ID": "MT", "日期": "2026-12-18",
             "食材成本": "5200", "包装成本": "860", "佣金": "1450", "配送费": "620"},
        ],
    ),
    "delivery_settle": Template(
        code="delivery_settle",
        name="外卖月度结算（按门店×平台×月）",
        description="导入平台账单的月度佣金、配送费、结算额。填了即视为“已结算”，会覆盖原有的缺失状态。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("平台ID", "platform_id", aliases=PLATFORM_ID_ALIASES),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("佣金", "commission", kind="float", aliases=("平台佣金", "佣金金额")),
            Column("配送费", "ship_fee", kind="float", aliases=("商家配送费", "配送成本")),
            # 已结算净销售额（扣费后贡献率的分母），是平台账单的原始口径，不是靠本表其他列算出来的，
            # 所以保留为用户填写
            Column("已结算净销售额", "net_sales_settled", kind="float",
                   aliases=("净销售额", "结算净额", "已结算金额", "结算销售额")),
        ],
        sample=[
            {"门店ID": "62296529", "平台ID": "ELM", "月份": "2026-11",
             "佣金": "12000", "配送费": "4800", "已结算净销售额": "168000"},
        ],
    ),
    "review": Template(
        code="review",
        name="点评月度快照（按门店×月）",
        description="导入门店点评评分、评价数、差评数与差评主题分布。快照日期按当月最后一天自动生成。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("评分", "rating", kind="float", aliases=("星级", "店铺评分", "综合评分")),
            Column("评价数", "review_count", kind="int", aliases=("评价数量", "评论数", "评价条数")),
            Column("差评数", "bad_count", kind="int", aliases=("差评数量", "差评条数")),
            Column("服务差评", "bad_service", kind="int", required=False),
            Column("环境差评", "bad_env", kind="int", required=False),
            Column("口味差评", "bad_taste", kind="int", required=False),
            Column("等待差评", "bad_wait", kind="int", required=False),
            Column("价格差评", "bad_price", kind="int", required=False),
            Column("其他差评", "bad_other", kind="int", required=False),
            Column("收藏数", "collect_count", kind="int", required=False),
            Column("打卡数", "checkin_count", kind="int", required=False),
        ],
        sample=[
            {"门店ID": "17977203", "月份": "2026-11", "评分": "4.65", "评价数": "1280",
             "差评数": "46", "服务差评": "18", "环境差评": "8", "口味差评": "12",
             "等待差评": "5", "价格差评": "2", "其他差评": "1", "收藏数": "3200", "打卡数": "860"},
        ],
    ),
    # 注意：菜品/套餐数据（FactItemSalesDaily）与营业日流水（FactSalesDaily）是完全不同的两张事实表。
    # 菜品页的“商品/套餐排行、畅销/滞销、套餐销售额占比”全部来自菜品日销，导入营业流水不会改变菜品页，
    # 所以菜品页必须使用本模板，且菜品编码必须在 dim_item 维表中存在（排行按维表补名称/品类）。
    "item_sales": Template(
        code="item_sales",
        name="菜品 / 套餐销售明细（按门店×菜品×日×餐段）",
        description="导入菜品或套餐的每日销量与销售额，用于「菜品与套餐」页的商品/套餐排行、畅销滞销识别、"
                    "套餐占比与调价前后对比。菜品编码必须已在菜品档案中（如与餐段属性一致，同一菜品不同餐段分行填）。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("日期", "biz_date", kind="date", aliases=BIZ_DATE_ALIASES),
            # 菜品编码必填（或填菜品名称由系统按名称回查编码，见 _validate_rows）；
            # 这里把 required 设为 False 是为了让“名称替代编码”的场景不被缺列校验提前拦下，
            # 真正的必填判断落在行级校验里（编码与名称至少有一个且能落到菜品档案）。
            Column("菜品编码", "item_id", required=False,
                   aliases=("商品编码", "菜品ID", "商品ID", "套餐编码", "套餐ID", "菜品编号", "商品编号")),
            Column("菜品名称", "item_name", required=False, aliases=("商品名称", "套餐名称", "品名")),
            Column("餐段", "meal_period", required=False, aliases=("用餐时段", "市别", "时段")),  # 非套餐留空
            Column("销量", "qty", kind="float", aliases=("数量", "销售数量", "售出数量", "销售份数", "份数")),
            Column("销售额", "amount", kind="float", aliases=("销售金额", "菜品销售额", "商品销售额", "实收金额", "金额")),
        ],
        sample=[
            {"门店ID": "17977203", "日期": "2026-12-18", "菜品编码": "L-经典-晚市-成人",
             "菜品名称": "经典套餐·晚市·成人", "餐段": "晚市", "销量": "6", "销售额": "2154"},
        ],
    ),
    # 会员日汇总（FactMemberDaily）与「重点账户」「会员等级」两个特殊版块的数据源不同：
    # - 会员日汇总 → 会员页 KPI、新增会员趋势；
    # - 会员等级结构来自个人消费明细（FactMemberTxnDaily.level），需要单独模板；
    # - 重点账户来自月度名单表（FactMemberKeyMonthly），需要单独模板。
    # 分成三个模板而不合并，是因为三者的主键粒度不同（日 / 人×日 / 人×月），合在一起会让用户填错粒度。
    "member_daily": Template(
        code="member_daily",
        name="会员日汇总（按门店×日）",
        description="导入门店每日会员新增、活跃、复购、消费与储值。用于会员页 KPI（新增/活跃/复购/会员消费金额/储值金额）"
                    "与近 12 个月新增会员趋势。同一门店同一天重复导入会覆盖旧值。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("日期", "biz_date", kind="date", aliases=BIZ_DATE_ALIASES),
            Column("新增会员", "new_members", kind="int", required=False, aliases=("新增会员数", "新会员", "新增")),
            Column("活跃会员", "active_members", kind="int", required=False, aliases=("活跃会员数", "活跃")),
            Column("复购会员", "repeat_members", kind="int", required=False, aliases=("复购会员数", "复购")),
            Column("消费次数", "txn_count", kind="int", required=False, aliases=("交易次数", "消费笔数", "订单数")),
            Column("消费金额", "txn_amount", kind="float", required=False, aliases=("会员消费金额", "交易金额")),
            Column("储值金额", "stored_amount", kind="float", required=False, aliases=("储值", "充值金额")),
            Column("储值退款", "stored_refund", kind="float", required=False, aliases=("储值退款金额", "退款金额")),
        ],
        sample=[
            {"门店ID": "17977203", "日期": "2026-12-18", "新增会员": "12", "活跃会员": "86",
             "复购会员": "31", "消费次数": "118", "消费金额": "26800", "储值金额": "8600", "储值退款": "1200"},
        ],
    ),
    "member_level": Template(
        code="member_level",
        name="会员等级结构（按门店×等级×月）",
        description="按门店×会员等级导入会员消费金额，用于「会员等级结构」占比图。"
                    "等级仅支持：黑金、金卡、银卡、普通；同一门店同一等级同一月份重复导入会覆盖旧值。"
                    "该表是月度汇总口径，与「会员日汇总」的日粒度不同，页面按月份归属统计。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("会员等级", "level", aliases=("等级", "会员级别"), required=True),
            Column("消费次数", "txn_count", kind="int", required=False, aliases=("交易次数", "消费笔数")),
            Column("消费金额", "txn_amount", kind="float", aliases=("会员消费金额", "交易金额")),
            Column("储值金额", "stored_amount", kind="float", required=False, aliases=("储值", "充值金额")),
        ],
        sample=[
            {"门店ID": "17977203", "月份": "2026-12", "会员等级": "金卡",
             "消费次数": "22", "消费金额": "12600", "储值金额": "3200"},
        ],
    ),
    "member_key_account": Template(
        code="member_key_account",
        name="重点账户名单（按门店×会员×月）",
        description="导入市场部登记的疑似黄牛/代购重点账户月度消费（会员 ID 请用脱敏编号）。"
                    "同一门店同月同一会员重复导入会覆盖旧值；页面只展示脱敏 ID。",
        columns=[
            Column("门店ID", "store_id", aliases=STORE_ID_ALIASES),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("会员ID", "member_id", aliases=("会员编号", "会员脱敏ID", "member_id")),
            Column("消费次数", "visits", kind="int", aliases=("到店次数", "次数")),
            Column("消费金额", "amount", kind="float", aliases=("金额", "消费额")),
            Column("套餐数量", "set_qty", kind="int", required=False, aliases=("套餐份数", "套餐数")),
        ],
        sample=[
            {"门店ID": "17977203", "月份": "2026-11", "会员ID": "M****8821",
             "消费次数": "18", "消费金额": "26500", "套餐数量": "42"},
        ],
    ),
    "wechat": Template(
        code="wechat",
        name="公众号月度快照（按品牌×月）",
        description="导入品牌公众号的新增关注、取消关注数，用于营销页「公众号净增」趋势（净增 = 新增 − 取消）。"
                    "品牌ID 见品牌字典（如 LATINA / ATORRE / CORTE / PARRILLA），快照日期按当月最后一天生成。",
        columns=[
            Column("品牌ID", "brand_id", aliases=("品牌编码", "品牌代码", "brand_id")),
            Column("月份", "month", kind="month", aliases=MONTH_ALIASES),
            Column("新增关注", "new_follow", kind="int", aliases=("新增关注数", "关注数", "新增粉丝")),
            Column("取消关注", "unfollow", kind="int", aliases=("取消关注数", "取关数")),
            Column("累计关注", "total_follow", kind="int", required=False, aliases=("总关注数", "粉丝总数")),
        ],
        sample=[
            {"品牌ID": "LATINA", "月份": "2026-11", "新增关注": "860", "取消关注": "210", "累计关注": "32000"},
        ],
    ),
}


def list_templates() -> list[dict]:
    """模板列表（给前端展示）。"""
    return [
        {
            "code": t.code,
            "name": t.name,
            "description": t.description,
            "columns": [
                {
                    "key": c.key,
                    "field": c.field,
                    "required": c.required,
                    "kind": c.kind,
                    "derived": c.derived,
                    "formula": c.formula,
                }
                for c in t.columns
            ],
            "sample": t.sample,
        }
        for t in TEMPLATES.values()
    ]


def template_csv(code: str) -> bytes:
    """生成模板 CSV（表头 + 示例行，带 BOM）。"""
    template = TEMPLATES[code]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([c.key for c in template.columns])
    for row in template.sample:
        writer.writerow([row.get(c.key, "") for c in template.columns])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def template_xlsx(code: str) -> bytes:
    """生成模板 Excel（.xlsx，表头 + 示例行），便于直接下载后填写。

    与 CSV 模板内容一致；多一个浅色表头样式，方便用户辨认第一行是表头。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    template = TEMPLATES[code]
    wb = Workbook()
    ws = wb.active
    ws.title = "导入模板"
    ws.append([c.key for c in template.columns])
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="EEF4FB")
    for row in template.sample:
        ws.append([row.get(c.key, "") for c in template.columns])
    # 列宽自适应，避免中文表头显示成 ###
    for idx, column in enumerate(template.columns, start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = max(12, len(column.key) * 2 + 4)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- 解析与校验


@dataclass(slots=True)
class RowError:
    row_no: int       # 表格中的行号（从 1 开始，含表头行）
    message: str


@dataclass(slots=True)
class _ParsedRow:
    row_no: int
    values: dict


# 允许上传的文件后缀：Excel（.xlsx/.xlsm）走 openpyxl 解析，其余按文本解析
EXCEL_SUFFIXES = (".xlsx", ".xlsm")


def _split_header_and_data(raw_rows: list[tuple], cell_text) -> tuple[list[str], list[tuple]]:
    """把 Excel 原始行拆成「合并后的表头」与「数据行」。

    商户中心收银汇总表是两行表头拼起来的：第 1 行给出前 21 列（日期、店铺名称、店铺ID、
    流水金额…），第 2 行给出后 100 列（堂食实收、外卖实收…）。若只把第 1 行当表头，
    第 2 行会被当成数据行 —— 它前 21 列恰好全空，于是每行都报“门店ID/日期不能为空”。

    判定方法：从顶部开始，凡是「第 0 列或前几列无任何数据形态」的行都算表头行；
    合并时按列位置取“第一个非空值”，保证两行表头都能落到同一列上。
    """
    header_lines: list[list[str]] = []
    data_rows: list[tuple] = []
    for idx, raw in enumerate(raw_rows):
        texts = [cell_text(v) for v in raw]
        # 前 3 列（日期/店铺名称/店铺ID）里有任何一个像“数据”（日期、数字、S 编号），就进入数据区
        head = texts[:3]
        is_data = any(_looks_like_value(v) for v in head)
        if is_data or (header_lines and not is_data and idx > 2):
            data_rows.append(raw)
            continue
        if not header_lines and not any(t for t in texts):
            # 跳过最顶部的完全空行
            continue
        header_lines.append(texts)
        if len(header_lines) >= 3:
            # 最多认 3 行表头；超过就说明文件结构异常，避免把大量数据行当表头吞掉
            raise ValueError("表头行过多，请检查文件是否缺少真实数据或存在说明行")
    if not header_lines:
        raise ValueError("Excel 文件为空或缺少表头")

    width = max(len(line) for line in header_lines)
    merged: list[str] = []
    for col in range(width):
        value = ""
        for line in header_lines:
            if col < len(line) and line[col]:
                value = line[col]
                break
        merged.append(value)
    # 去掉尾部多余空列（Excel 常见：保存时带出空白列）
    while merged and not merged[-1]:
        merged.pop()
    return _dedupe_headers(merged), data_rows


def _looks_like_value(text: str) -> bool:
    """判断一个单元格文本是否像“数据值”（日期/数字/门店编号），而非表头文字。"""
    text = text.strip()
    if not text:
        return False
    if re.fullmatch(r"\d{8}|\d{4}[-/]\d{1,2}[-/]\d{1,2}", text):
        return True
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return True
    return bool(re.fullmatch(r"S\d{4}", text))


def _is_header_row(raw: dict, header: list[str]) -> bool:
    """CSV 中偶尔重复出现的表头行（多段数据拼接的导出文件）。

    判断依据：整行所有单元格都能在原表头中找到同名项（忽略大小写/空白），
    并且没有数据形态（日期/数字）。这样的行不能当数据行处理，否则每列都会
    按“数字列无法转换 float”报错，把整批导入拖垮。
    """
    values = [str(v or "").strip() for v in raw.values()]
    if not any(values):
        return False
    header_norm = {_norm_header(h) for h in header if h}
    for v in values:
        if not v:
            continue
        if _looks_like_value(v):
            return False
        if _norm_header(v) not in header_norm:
            return False
    return True


def _parse_excel(content: bytes) -> tuple[list[str], list[dict]]:
    """解析 Excel 第一个工作表。返回 (表头, 数据行字典列表)，与 CSV 解析结果结构一致。

    优先按“字符串单元格”取值：Excel 里日期/数字可能是 datetime/float，需要转成文本再交给
    后面的统一类型转换（_to_date / _to_month / int(float(...))），避免手工判断类型。
    """
    from openpyxl import load_workbook

    try:
        # 不能用 read_only=True：WPS/Excel 保存的部分 xlsx（如带筛选表头、自定义列宽）只写入了
        # 不完整的 <dimension> 信息，只读模式会按错误的范围截断，只能读到第一列表头，
        # 表现为“明明文件里有列有数据，却报缺少必需列”。非只读模式会按实际单元格读取。
        wb = load_workbook(io.BytesIO(content), data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl 的异常类型较多，统一转成用户可读提示
        raise ValueError("Excel 文件无法读取，请确认是 .xlsx 格式且未损坏") from exc
    try:
        ws = wb.active
        if ws is None:
            raise ValueError("Excel 文件为空或缺少工作表")
        raw_rows = list(ws.iter_rows(values_only=True))
        if not raw_rows:
            raise ValueError("Excel 文件为空或缺少表头")

        def cell_text(value) -> str:
            if value is None:
                return ""
            if isinstance(value, datetime):
                # Excel 日期单元格读出来是 datetime，按导入模板约定输出 YYYY-MM-DD
                return value.strftime("%Y-%m-%d")
            if isinstance(value, date):
                return value.strftime("%Y-%m-%d")
            if isinstance(value, float) and value.is_integer():
                # 38600.0 这类整数型浮点按整数文本输出，避免日期/门店ID 被写成 “.0”
                return str(int(value))
            return str(value).strip()

        # 生成唯一列键：同名列（如商户中心表里“小计”出现 4 次）追加 #2、#3 防止互相覆盖
        effective_header, data_rows = _split_header_and_data(raw_rows, cell_text)

        rows: list[dict] = []
        for raw in data_rows:
            cleaned = {}
            for i, key in enumerate(effective_header):
                value = raw[i] if i < len(raw) else None
                cleaned[key] = cell_text(value)
            if any(cleaned.values()):
                rows.append(cleaned)
        return effective_header, rows
    finally:
        wb.close()


def _parse_csv(content: bytes) -> tuple[list[str], list[dict]]:
    """解析 CSV（兼容 UTF-8 BOM / GBK）。返回 (表头, 数据行字典列表)。"""
    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("文件编码无法识别，请另存为 UTF-8 或 GBK 格式的 CSV")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("文件为空或缺少表头")
    header = [h.strip() for h in reader.fieldnames]
    rows: list[dict] = []
    for raw in reader:
        cleaned = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
        if any(cleaned.values()):
            rows.append(cleaned)
    return header, rows


def _parse_file(file_name: str, content: bytes) -> tuple[list[str], list[dict]]:
    """按文件名称分派：Excel 文件用 Excel 解析，其余按 CSV 文本解析。"""
    lowered = (file_name or "").lower()
    if lowered.endswith(EXCEL_SUFFIXES):
        return _parse_excel(content)
    # 旧版 .xls 不被 openpyxl 支持；直接给出明确指引，避免用户误以为文件损坏
    if lowered.endswith(".xls"):
        raise ValueError("暂不支持旧版 .xls 文件，请在 Excel 中“另存为” .xlsx 后重新上传")
    return _parse_csv(content)


def _to_date(text: str) -> date:
    """支持 2026-12-18 / 2026/12/18 / 20261218 三种写法。"""
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"日期格式无法识别：{text}（应为 2026-12-18）")


def _to_month(text: str) -> str:
    """支持 2026-12 / 2026/12 / 202612。"""
    normalized = text.replace("/", "-")
    if len(normalized) == 6 and normalized.isdigit():
        normalized = f"{normalized[:4]}-{normalized[4:]}"
    try:
        datetime.strptime(normalized, "%Y-%m")
    except ValueError as exc:
        raise ValueError(f"月份格式无法识别：{text}（应为 2026-12）") from exc
    return normalized


def _dedupe_headers(header: list[str]) -> list[str]:
    """给重复列名追加序号后缀，保证每列键唯一（如 账单数量、账单数量#2）。"""
    counts: dict[str, int] = {}
    result: list[str] = []
    for item in header:
        base = item.strip()
        counts[base] = counts.get(base, 0) + 1
        if counts[base] == 1:
            result.append(base)
        else:
            result.append(f"{base}#{counts[base]}")
    return result


def _base_header(name: str) -> str:
    """去掉唯一化序号后缀（如 账单数量#2 → 账单数量），便于列名匹配。"""
    return re.sub(r"#\d+$", "", name or "").strip()


def _norm_header(name: str) -> str:
    """把列名归一化成可比较形式，用于跨系统列名匹配。

    处理五类最常见的写法差异，避免“一字之差就整批拒绝”：
    1. 空白：外部导出常带前后或中间空格（“店铺 ID” vs “店铺ID”）；
    2. 全角：中文输入法下可能出现全角字母数字（“ＳｔｏｒｅＩＤ”）；
    3. 备注后缀：表头常带单位或说明，如“流水金额(元)”“店铺ID（必填）”，
       括号内容属于填报说明而非列名，匹配时应忽略；
    4. 异体字：财务场景“账”与“帐”长期混用（账单/帐单、账号/帐号）；
    5. 唯一化序号：同名列被追加 #2 后缀，匹配前先去掉。
    """
    if not name:
        return ""
    # NFKC 把全角字符折叠成半角，中文汉字不受影响
    text = unicodedata.normalize("NFKC", _base_header(str(name))).strip()
    text = re.sub(r"[（(][^）)]*[)）]", "", text)
    # 异体字统一到规范写法，必须在比较前完成，否则“帐单”与“账单”永远对不上
    text = text.translate(_CN_VARIANT_TABLE)
    return re.sub(r"\s+", "", text).lower()


# 常见异体/旧写法 → 规范写法。财务与后台系统里两套字长期并存，需要显式归一。
_CN_VARIANT_TABLE = str.maketrans({"帐": "账"})

# 尾部量词与单位：“账单数量”“账单数”“账单”在业务上是同一列，写法差异只在后缀。
# 只在宽松匹配阶段去掉，且不动词干，避免把“实收”和“流水”这类语义不同的列合并。
_NORM_SUFFIXES = ("数量", "笔数", "个数", "次数", "金额", "数", "量", "额", "笔")


def _norm_loose(name: str) -> str:
    """温和归一化：在严格归一化基础上去掉尾部量词，用于严格匹配失败后的兜底。

    以“账单数量”为例，严格归一化后是“账单数量”，与别名“账单数”仍差一个字；
    去掉尾部“数量”后得到“账单”，即可与“账单”类别名对齐。
    仅去尾部且要求剩余至少 2 个字，防止“数量”被整词削成空串而误配到任意列。
    """
    text = _norm_header(name)
    for suffix in _NORM_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix) + 1:
            return text[: -len(suffix)]
    return text


def _resolve_columns(template: Template, header: list[str]) -> tuple[dict[str, str], list[dict]]:
    """把模板列解析到文件里的实际表头，返回 (字段→实际表头, 识别明细)。

    两阶段匹配，优先保证准确性：
    1. 严格阶段：标准列名与别名按归一化后完全相等才算命中。文件里同时存在
       “流水”和“流水金额”时，取标准列名那一列，不会被别名把更准确的数据挤掉；
    2. 宽松阶段：仅处理严格阶段没匹配上的列，忽略尾部量词后再比一次，
       用来兜住“账单数量”“流水额”这类同一列的写法变体。
    同一列一旦被某个字段占用就不会再复用，避免一列被映射到两个字段。
    """
    norm_to_header: dict[str, str] = {}
    for item in header:
        key = _norm_header(item)
        # 同一归一化列名只保留首次出现，重复列（如两列都叫“门店ID”）按第一列取值
        if key and key not in norm_to_header:
            norm_to_header[key] = item

    resolved: dict[str, str] = {}
    details: list[dict] = []
    used_headers: set[str] = set()

    def _take(column: Column, actual: str) -> None:
        resolved[column.field] = actual
        used_headers.add(actual)
        details.append({
            "field": column.field,
            "template_key": column.key,
            "header": actual,
            # 命中的是别名/变体时前端提示“店铺ID → 门店ID”，让用户看得见系统认了什么
            "via_alias": _norm_header(actual) != _norm_header(column.key),
        })

    # 第一阶段：严格匹配
    for column in template.columns:
        for candidate in (column.key, *column.aliases):
            actual = norm_to_header.get(_norm_header(candidate))
            if actual is None or actual in used_headers:
                continue
            _take(column, actual)
            break

    # 第二阶段：宽松匹配（去尾部量词），只补第一阶段漏掉的列
    for column in template.columns:
        if column.field in resolved:
            continue
        targets = {_norm_loose(candidate) for candidate in (column.key, *column.aliases)}
        for actual in norm_to_header.values():
            if actual in used_headers:
                continue
            if _norm_loose(actual) in targets:
                _take(column, actual)
                break

    return resolved, details


def _missing_columns(template: Template, resolved: dict[str, str]) -> list[str]:
    """必需的输入列若都没匹配到，返回带别名提示的中文说明。

    派生列（derived，如“实收”）由系统计算，缺失不影响导入——用户按“不填实收”的想法
    删掉整列也能正常导入，不会再被报“缺少必需列：实收”。
    """
    missing: list[str] = []
    for column in template.columns:
        if not column.required or column.derived:
            continue
        if column.field in resolved:
            continue
        if column.aliases:
            missing.append(f"{column.key}（也接受：{'、'.join(column.aliases)}）")
        else:
            missing.append(column.key)
    return missing


def _is_summary_row(raw: dict, resolved: dict[str, str], template: Template | None = None) -> bool:
    """判断一行是否是“合计/汇总行”。

    特征：门店ID、日期、平台ID 等主键维度全为空，但流水/金额类字段有值。
    商户中心收银汇总表最后一行就是这种“只有金额合计、没有店铺”的行，无法入库，
    也不应让用户误以为是自己的数据缺失。

    template 用于区分“该模板是否真的有主键列”：像菜品导入的「菜品编码」、会员导入的
    「会员ID」没有命中时（列名写错/文件不是该模板），整行主键都会为空，此时不能当作
    汇总行跳过，否则会给出“0 行可导入”的误导性结果，应让必填校验正常报错。
    """
    def _get(field: str) -> str:
        name = resolved.get(field)
        return (raw.get(name, "") or "").strip() if name else ""

    key_fields = ("store_id", "biz_date", "month", "platform_id")
    if template is not None and template.code == "item_sales":
        # 菜品编码是菜品主键，但允许“只填名称”：只要编码或名称任一列被识别到，就按数据行处理；
        # 两列都没识别到时不能把整行当汇总跳过，应让必填/档案校验正常报错。
        if "item_id" in resolved or "item_name" in resolved:
            key_fields = ("store_id", "biz_date", "item_id", "item_name")
        else:
            return False
    elif template is not None and template.code == "member_daily":
        if "store_id" in resolved and "biz_date" in resolved:
            key_fields = ("store_id", "biz_date")
        else:
            return False
    elif template is not None and template.code == "member_level":
        if "store_id" in resolved and "month" in resolved:
            key_fields = ("store_id", "month", "level")
        else:
            return False
    elif template is not None and template.code == "member_key_account":
        if "member_id" in resolved or "month" in resolved:
            key_fields = ("store_id", "month", "member_id")
        else:
            return False
    elif template is not None and template.code == "wechat":
        if "brand_id" in resolved:
            key_fields = ("brand_id", "month")
        else:
            return False
    has_any_key = any(_get(f) for f in key_fields)
    if has_any_key:
        return False
    value_fields = (
        "gross_amount", "net_amount", "discount_amount", "budget_amount",
        "guest_count", "order_count", "food_cost",
        "qty", "amount", "new_members", "txn_amount", "new_follow",
    )
    return any(_get(f) for f in value_fields)


def _validate_rows(
    db: Session,
    template: Template,
    rows: list[dict],
    stores: set[str],
    platforms: set[str],
    resolved: dict[str, str],
) -> tuple[list[_ParsedRow], list[RowError], list[RowError]]:
    """逐行解析与校验：类型、必填、维度是否存在、业务约束。

    resolved 给出“模板字段 → 文件实际表头”，取值一律走它，因此列名只要被识别过
    （标准名或别名）就能正常读到；未被识别的列不参与校验，多余列自动忽略。
    返回 (可导入行, 错误行, 自动忽略行) 三部分——汇总行不算错误，单独列给用户看。

    菜品类模板额外校验菜品编码在菜品维表存在、餐段与菜品档案的餐段不冲突（避免把
    “晚市”数据挂到午市专供套餐上算错排行）；品牌类模板校验品牌 ID 存在。
    """
    parsed: list[_ParsedRow] = []
    errors: list[RowError] = []
    skipped: list[RowError] = []

    # 预加载维表：菜品（item_id→行，含 meal_period）与品牌 ID 集合。
    # 只对需要它们的模板加载，避免每条导入都多查两张表。
    item_dim: dict[str, DimItem] = {}
    if template.code == "item_sales":
        item_dim = {i.item_id: i for i in db.execute(select(DimItem)).scalars()}
    brand_ids: set[str] = set()
    if template.code == "wechat":
        brand_ids = set(db.execute(select(DimBrand.brand_id)).scalars().all())
    # 菜品类导入需要“按名称找编码”的兜底：文件里没有菜品编码列、只给了名称时，
    # 按 dim_item.item_name 精确匹配（同名多编码视为歧义，报错让用户改用编码）。
    name_to_items: dict[str, list[DimItem]] = {}
    if template.code == "item_sales":
        for item in item_dim.values():
            name_to_items.setdefault(item.item_name, []).append(item)

    for index, raw in enumerate(rows, start=2):  # 第 1 行是表头
        values: dict = {}
        row_errors: list[str] = []
        # 整行是否为“合计/汇总行”：商户中心导出在表尾带一行只有金额、无日期无店铺的合计。
        # 这类行没有业务主键，无法入库，直接跳过并单独提示，不当作错误阻塞整批导入。
        if _is_summary_row(raw, resolved, template):
            skipped.append(RowError(index, "汇总行（无门店/日期），已自动忽略"))
            continue
        # 重复表头行（多段拼接的 CSV）：不是数据也不是汇总，直接忽略
        if _is_header_row(raw, list(resolved.values()) or []):
            skipped.append(RowError(index, "重复表头行，已自动忽略"))
            continue

        for column in template.columns:
            header_name = resolved.get(column.field)
            text = (raw.get(header_name, "") if header_name else "").strip()
            if not text:
                # 派生列（如“实收”）由系统计算，文件里空着是正常的，不报“不能为空”
                if column.required and not column.derived:
                    row_errors.append(f"{column.key} 不能为空")
                else:
                    values[column.field] = None
                continue
            try:
                if column.kind == "date":
                    values[column.field] = _to_date(text)
                elif column.kind == "month":
                    values[column.field] = _to_month(text)
                elif column.kind == "int":
                    values[column.field] = int(float(text))
                elif column.kind == "float":
                    values[column.field] = round(float(text), 2)
                else:
                    values[column.field] = text
            except ValueError as exc:
                row_errors.append(str(exc))

        # 维度存在性校验：store_id 就是商户中心 8 位店铺ID，直接比对即可
        store_id = values.get("store_id")
        if store_id and store_id not in stores:
            row_errors.append(
                f"门店「{store_id}」不在门店档案中（应填商户中心 8 位店铺ID，如 40144820）"
            )
        platform_id = values.get("platform_id")
        if platform_id is not None and platform_id not in platforms:
            row_errors.append(f"平台ID {platform_id} 不存在")

        # 业务约束：实收是派生字段，由系统按“流水 − 优惠金额”计算，不再要求用户填写，
        # 也不因用户手填的对不上而报错（以公式结果为准，见下）
        if template.code == "sales_patch" and not row_errors:
            gross = values.get("gross_amount") or 0
            discount = values.get("discount_amount") or 0
            if discount > gross:
                row_errors.append("优惠金额不得大于流水")
            if discount < 0 or gross < 0:
                row_errors.append("流水与优惠金额不能为负数")
            # 无论文件里有没有填“实收”，一律用公式重算，保证与口径唯一来源一致
            values["net_amount"] = round(gross - discount, 2)

        # 菜品类业务校验与维表映射：编码与名称至少给一个，再按档案回查/校验
        if template.code == "item_sales" and not row_errors:
            item_id = values.get("item_id")
            # 只给了菜品名称（未填编码）时，按名称回查编码。
            # 「菜品编码」在模板里设为 required=False（见模板注释），缺列/留空都在这里兜底。
            if not item_id and values.get("item_name"):
                candidates = name_to_items.get(values["item_name"], [])
                if len(candidates) == 1:
                    item_id = candidates[0].item_id
                    values["item_id"] = item_id
                elif not candidates:
                    row_errors.append(f"菜品名称「{values['item_name']}」不在菜品档案中")
                else:
                    row_errors.append(
                        f"菜品名称「{values['item_name']}」对应多个编码（{'、'.join(c.item_id for c in candidates[:5])}），请改填菜品编码"
                    )
            elif not item_id:
                row_errors.append("菜品编码与菜品名称不能同时为空")
            if item_id and item_id not in item_dim:
                row_errors.append(
                    f"菜品编码「{item_id}」不在菜品档案中（请先从「菜品与套餐」商品明细或菜品维表确认编码）"
                )
            if not row_errors and item_id:
                dim = item_dim[item_id]
                values["item_name"] = values.get("item_name") or dim.item_name
                meal = (values.get("meal_period") or "").strip()
                # 餐段口径：菜品档案 meal_period 非空（如午市专供）时，导入餐段必须与之一致；
                # 档案为空的普通菜品，导入餐段允许为空（计入全餐段）。
                if dim.meal_period and meal and dim.meal_period != meal:
                    row_errors.append(
                        f"菜品「{dim.item_name}」档案餐段为「{dim.meal_period}」，与导入餐段「{meal}」不一致"
                    )
                if dim.meal_period and not meal:
                    values["meal_period"] = dim.meal_period
                if values.get("amount") is None or values.get("amount") < 0:
                    row_errors.append("销售额不能为负数")
                if values.get("qty") is None or values["qty"] < 0:
                    row_errors.append("销量不能为负数")

        # 会员日汇总：数值型指标允许缺失（按 0 计），但不能为负（负会员/负消费无业务意义）
        if template.code == "member_daily" and not row_errors:
            for f, label in (("new_members", "新增会员"), ("active_members", "活跃会员"),
                             ("repeat_members", "复购会员"), ("txn_count", "消费次数")):
                if (values.get(f) or 0) < 0:
                    row_errors.append(f"{label}不能为负数")
            for f, label in (("txn_amount", "消费金额"), ("stored_amount", "储值金额"),
                             ("stored_refund", "储值退款")):
                if (values.get(f) or 0) < 0:
                    row_errors.append(f"{label}不能为负数")

        # 会员等级：等级必须是固定枚举，消费金额不能为负
        if template.code == "member_level" and not row_errors:
            if values.get("level") not in MEMBER_LEVELS:
                row_errors.append(f"会员等级「{values.get('level')}」无效，仅支持：{'、'.join(MEMBER_LEVELS)}")
            if (values.get("txn_amount") or 0) < 0:
                row_errors.append("消费金额不能为负数")

        # 重点账户：会员ID、消费次数、金额不能缺省为负；门店必须在 scope 内（后续条目校验）
        if template.code == "member_key_account" and not row_errors:
            if not (values.get("member_id") or "").strip():
                row_errors.append("会员ID 不能为空")
            if (values.get("visits") or 0) < 0:
                row_errors.append("消费次数不能为负数")
            if (values.get("amount") or 0) < 0:
                row_errors.append("消费金额不能为负数")

        # 公众号：品牌 ID 必须存在，新增/取消关注不能为负
        if template.code == "wechat" and not row_errors:
            if values.get("brand_id") not in brand_ids:
                row_errors.append(f"品牌ID「{values.get('brand_id')}」不存在（如 LATINA / ATORRE / CORTE / PARRILLA）")
            if (values.get("new_follow") or 0) < 0 or (values.get("unfollow") or 0) < 0:
                row_errors.append("新增关注与取消关注不能为负数")

        if row_errors:
            errors.append(RowError(index, "；".join(row_errors)))
            continue
        parsed.append(_ParsedRow(index, values))

    return parsed, errors, skipped


def _load_dimensions(db: Session) -> tuple[set[str], set[str]]:
    """加载门店/平台维表。门店主键即商户中心 8 位店铺ID，无需任何编号换算。"""
    stores = set(db.execute(select(DimStore.store_id)).scalars().all())
    platforms = set(db.execute(select(DimPlatform.platform_id)).scalars().all())
    return stores, platforms


# ---------------------------------------------------------------- 入库


def _apply(db: Session, template: Template, parsed: list[_ParsedRow]) -> tuple[int, int]:
    """按模板把解析行写入事实表（upsert），返回 (新增行数, 更新行数)。"""
    inserted = 0
    updated = 0

    if template.code == "budget":
        for row in parsed:
            v = row.values
            obj = db.get(FactBudgetMonthly, {"store_id": v["store_id"], "month": v["month"]})
            if obj is None:
                db.add(FactBudgetMonthly(store_id=v["store_id"], month=v["month"],
                                         budget_amount=v["budget_amount"], caliber="net_amount"))
                inserted += 1
            else:
                obj.budget_amount = v["budget_amount"]
                updated += 1

    elif template.code == "sales_patch":
        for row in parsed:
            v = row.values
            obj = db.get(FactSalesDaily, {"store_id": v["store_id"], "biz_date": v["biz_date"]})
            if obj is None:
                db.add(FactSalesDaily(
                    store_id=v["store_id"], biz_date=v["biz_date"],
                    gross_amount=v["gross_amount"], discount_amount=v["discount_amount"],
                    net_amount=v["net_amount"], guest_count=v["guest_count"],
                    order_count=v["order_count"], data_status="ok",
                ))
                inserted += 1
            else:
                obj.gross_amount = v["gross_amount"]
                obj.discount_amount = v["discount_amount"]
                obj.net_amount = v["net_amount"]
                obj.guest_count = v["guest_count"]
                obj.order_count = v["order_count"]
                obj.data_status = "ok"  # 补录即视为已补齐缺失
                updated += 1

    elif template.code == "delivery_cost":
        for row in parsed:
            v = row.values
            obj = db.get(FactDeliveryDaily, {
                "store_id": v["store_id"], "platform_id": v["platform_id"], "biz_date": v["biz_date"],
            })
            if obj is None:
                # 新行没有营业额，仅记录成本与费用；net_sales_covered 置 0 记为未覆盖
                db.add(FactDeliveryDaily(
                    store_id=v["store_id"], platform_id=v["platform_id"], biz_date=v["biz_date"],
                    food_cost=v["food_cost"], pack_cost=v["pack_cost"],
                    commission=v["commission"], ship_fee=v["ship_fee"],
                ))
                inserted += 1
            else:
                obj.food_cost = v["food_cost"]
                obj.pack_cost = v["pack_cost"]
                obj.commission = v["commission"]
                obj.ship_fee = v["ship_fee"]
                if v["commission"] is not None and v["ship_fee"] is not None:
                    obj.data_status = "ok"
                updated += 1

    elif template.code == "delivery_settle":
        for row in parsed:
            v = row.values
            obj = db.get(FactDeliverySettleMonthly, {
                "store_id": v["store_id"], "platform_id": v["platform_id"], "month": v["month"],
            })
            if obj is None:
                db.add(FactDeliverySettleMonthly(
                    store_id=v["store_id"], platform_id=v["platform_id"], month=v["month"],
                    commission=v["commission"], ship_fee=v["ship_fee"],
                    net_sales_settled=v["net_sales_settled"], settle_status="ok",
                ))
                inserted += 1
            else:
                obj.commission = v["commission"]
                obj.ship_fee = v["ship_fee"]
                obj.net_sales_settled = v["net_sales_settled"]
                obj.settle_status = "ok"
                updated += 1

    elif template.code == "review":
        for row in parsed:
            v = row.values
            month = v["month"]
            snapshot_date = _month_end(month)
            obj = db.get(FactReviewSnapshot, {"store_id": v["store_id"], "snapshot_date": snapshot_date})
            payload = {
                "rating": v["rating"], "review_count": v["review_count"], "bad_count": v["bad_count"],
                "bad_service": v["bad_service"] or 0, "bad_env": v["bad_env"] or 0,
                "bad_taste": v["bad_taste"] or 0, "bad_wait": v["bad_wait"] or 0,
                "bad_price": v["bad_price"] or 0, "bad_other": v["bad_other"] or 0,
                "collect_count": v["collect_count"] or 0, "checkin_count": v["checkin_count"] or 0,
            }
            if obj is None:
                db.add(FactReviewSnapshot(store_id=v["store_id"], snapshot_date=snapshot_date, **payload))
                inserted += 1
            else:
                for key, value in payload.items():
                    setattr(obj, key, value)
                updated += 1

    elif template.code == "item_sales":
        # 主键 store_id + item_id + biz_date + meal_period。同一菜品同一天午市/晚市是两行，
        # 餐段为空（普通菜品）时主键值为 ""，与种子数据口径一致。
        for row in parsed:
            v = row.values
            meal = (v.get("meal_period") or "").strip()
            obj = db.get(FactItemSalesDaily, {
                "store_id": v["store_id"], "item_id": v["item_id"],
                "biz_date": v["biz_date"], "meal_period": meal,
            })
            if obj is None:
                db.add(FactItemSalesDaily(
                    store_id=v["store_id"], item_id=v["item_id"], biz_date=v["biz_date"],
                    meal_period=meal, qty=v.get("qty") or 0, amount=v.get("amount") or 0,
                ))
                inserted += 1
            else:
                obj.qty = v.get("qty") or 0
                obj.amount = v.get("amount") or 0
                updated += 1

    elif template.code == "member_daily":
        for row in parsed:
            v = row.values
            obj = db.get(FactMemberDaily, {"store_id": v["store_id"], "biz_date": v["biz_date"]})
            payload = {
                "new_members": int(v.get("new_members") or 0),
                "active_members": int(v.get("active_members") or 0),
                "repeat_members": int(v.get("repeat_members") or 0),
                "txn_count": int(v.get("txn_count") or 0),
                "txn_amount": float(v.get("txn_amount") or 0),
                "stored_amount": float(v.get("stored_amount") or 0),
                "stored_refund": float(v.get("stored_refund") or 0),
            }
            if obj is None:
                db.add(FactMemberDaily(store_id=v["store_id"], biz_date=v["biz_date"], **payload))
                inserted += 1
            else:
                for key, value in payload.items():
                    setattr(obj, key, value)
                updated += 1

    elif template.code == "member_level":
        # 会员等级结构表 FactMemberTxnDaily 是个人粒度（member_id×store_id×biz_date），
        # 等级结构只关心等级汇总，因此把同一门店同一等级同月的数据聚合后落到一个合成成员键
        # （member_id="LVL-<等级>"，biz_date=当月最后一天），这样：
        #   1) 等级结构图（按 level 汇总 txn_amount）的占比正确；
        #   2) 不污染真实会员的个人明细（合成键满足 LVL- 前缀，且明细页按会员查询时不会被当作真实会员）。
        # 注意：月粒度是历史数据形态（种子数据也是按月落账），与会员日汇总的日粒度是两套口径。
        for row in parsed:
            v = row.values
            month = v["month"]
            biz_date = _month_end(month)
            member_id = f"LVL-{v['level']}"
            obj = db.get(FactMemberTxnDaily, {
                "member_id": member_id, "store_id": v["store_id"], "biz_date": biz_date,
            })
            payload = {
                "txn_count": int(v.get("txn_count") or 0),
                "txn_amount": float(v.get("txn_amount") or 0),
                "stored_amount": float(v.get("stored_amount") or 0),
                "level": v["level"],
            }
            if obj is None:
                db.add(FactMemberTxnDaily(member_id=member_id, store_id=v["store_id"],
                                          biz_date=biz_date, **payload))
                inserted += 1
            else:
                for key, value in payload.items():
                    setattr(obj, key, value)
                updated += 1

    elif template.code == "member_key_account":
        # 重点账户月度表按 (member_id, month, store_id) 主键；brand_id 取门店所属品牌，
        # 与 FactMemberKeyMonthly 口径一致（aggregate_key_accounts 用 brand_id 展示/导出）。
        stores_brand = {
            s.store_id: s.brand_id for s in db.execute(select(DimStore)).scalars()
        }
        for row in parsed:
            v = row.values
            obj = db.get(FactMemberKeyMonthly, {
                "member_id": v["member_id"], "month": v["month"], "store_id": v["store_id"],
            })
            payload = {
                "brand_id": stores_brand.get(v["store_id"], ""),
                "visits": int(v.get("visits") or 0),
                "amount": float(v.get("amount") or 0),
                "set_qty": int(v.get("set_qty") or 0),
            }
            if obj is None:
                db.add(FactMemberKeyMonthly(member_id=v["member_id"], month=v["month"],
                                            store_id=v["store_id"], **payload))
                inserted += 1
            else:
                for key, value in payload.items():
                    setattr(obj, key, value)
                updated += 1

    elif template.code == "wechat":
        for row in parsed:
            v = row.values
            snapshot_date = _month_end(v["month"])
            obj = db.get(FactWechatSnapshot, {"brand_id": v["brand_id"], "snapshot_date": snapshot_date})
            payload = {
                "new_follow": int(v.get("new_follow") or 0),
                "unfollow": int(v.get("unfollow") or 0),
                "total_follow": int(v.get("total_follow") or 0),
            }
            if obj is None:
                db.add(FactWechatSnapshot(brand_id=v["brand_id"], snapshot_date=snapshot_date, **payload))
                inserted += 1
            else:
                for key, value in payload.items():
                    setattr(obj, key, value)
                updated += 1

    else:
        raise ValueError(f"未知模板：{template.code}")

    return inserted, updated


def _month_end(month: str) -> date:
    """月份最后一天（2026-11 → 2026-11-30）。"""
    from datetime import timedelta

    year, mm = int(month[:4]), int(month[5:7])
    next_first = date(year + 1, 1, 1) if mm == 12 else date(year, mm + 1, 1)
    return next_first - timedelta(days=1)


# ---------------------------------------------------------------- 对外接口


def preview_import(
    db: Session, template_code: str, file_name: str, content: bytes
) -> dict:
    """校验预览：不落库，返回可导入行数与逐行错误。"""
    template = TEMPLATES.get(template_code)
    if template is None:
        raise KeyError(f"未知导入模板：{template_code}")
    header, rows = _parse_file(file_name, content)
    resolved, mapping = _resolve_columns(template, header)
    missing_cols = _missing_columns(template, resolved)
    if missing_cols:
        # 把文件里真实存在的列一并回显：只报“缺日期”用户无从判断是自己少列了，
        # 还是列名没被认出（例如“帐单数量”与“账单数”这种一字之差）。
        actual_columns = "、".join(h for h in header if h)
        message = f"缺少必需列：{'、'.join(missing_cols)}"
        if actual_columns:
            message += f"。文件中的列：{actual_columns}"
        return {
            "template_code": template_code,
            "template_name": template.name,
            "file_name": file_name,
            "total_rows": len(rows),
            "valid_rows": 0,
            "error_rows": len(rows),
            "errors": [{"row_no": 1, "message": message}],
            "preview": [],
            "computed": {},
            "column_mapping": mapping,
        }
    stores, platforms = _load_dimensions(db)
    parsed, errors, skipped = _validate_rows(
        db, template, rows, stores, platforms, resolved
    )

    computed_preview: list[dict] = []
    for p in parsed[:5]:
        item = {"row_no": p.row_no}
        if template.code == "sales_patch":
            item["net_amount"] = p.values.get("net_amount")
        computed_preview.append(item)

    # store_id 本身就是商户中心 8 位店铺ID，页面直接展示即可，不再需要额外的对照字段
    preview_rows: list[dict] = [dict(p.values) for p in parsed[:5]]

    return {
        "template_code": template_code,
        "template_name": template.name,
        "file_name": file_name,
        "total_rows": len(rows),
        "valid_rows": len(parsed),
        "error_rows": len(errors),
        "skipped_rows": len(skipped),
        "errors": [{"row_no": e.row_no, "message": e.message} for e in errors[:50]],
        "skipped": [{"row_no": e.row_no, "message": e.message} for e in skipped[:20]],
        "preview": preview_rows,
        # 派生列（系统自动算好的值）单独给一份，前端在预览表里以“系统计算”样式展示
        "computed": {
            "columns": [c.key for c in template.columns if c.derived],
            "rows": computed_preview,
        },
        # 列识别结果：标准列名与别名分别来自文件哪一列，前端据此提示“店铺ID→门店ID”
        "column_mapping": mapping,
    }


def submit_import(
    db: Session, ctx: UserContext, template_code: str, file_name: str, content: bytes
) -> dict:
    """正式导入：校验通过的行入库，失败行不入库；记录批次。"""
    template = TEMPLATES.get(template_code)
    if template is None:
        raise KeyError(f"未知导入模板：{template_code}")
    header, rows = _parse_file(file_name, content)
    resolved, _mapping = _resolve_columns(template, header)
    missing_cols = _missing_columns(template, resolved)
    if missing_cols:
        actual_columns = "、".join(h for h in header if h)
        message = f"缺少必需列：{'、'.join(missing_cols)}"
        if actual_columns:
            message += f"。文件中的列：{actual_columns}"
        raise ValueError(message)

    stores, platforms = _load_dimensions(db)
    parsed, errors, skipped = _validate_rows(
        db, template, rows, stores, platforms, resolved
    )

    inserted = updated = 0
    if parsed:
        inserted, updated = _apply(db, template, parsed)

    # 数据更新时间同步刷新：只有确有行入库时才改，避免“整批校验失败也刷新更新时间”的误导
    if parsed:
        _touch_freshness(db, template.code)

    if errors and parsed:
        status = "partial"
    elif errors:
        status = "failed"
    else:
        status = "success"

    batch = AppImportBatch(
        batch_no=f"IM{datetime.now().strftime('%Y%m%d%H%M%S%f')[:18]}",
        template_code=template.code,
        template_name=template.name,
        file_name=file_name,
        user_id=ctx.user_id,
        user_name=ctx.display_name,
        status=status,
        total_rows=len(rows),
        success_rows=len(parsed),
        failed_rows=len(errors),
        insert_rows=inserted,
        update_rows=updated,
        error_preview=json.dumps(
            [{"row_no": e.row_no, "message": e.message} for e in errors[:20]], ensure_ascii=False
        ),
    )
    db.add(batch)
    db.commit()

    return {
        "batch_no": batch.batch_no,
        "template_code": template.code,
        "template_name": template.name,
        "status": status,
        "total_rows": len(rows),
        "success_rows": len(parsed),
        "failed_rows": len(errors),
        "skipped_rows": len(skipped),
        "insert_rows": inserted,
        "update_rows": updated,
        "errors": [{"row_no": e.row_no, "message": e.message} for e in errors[:50]],
        "skipped": [{"row_no": e.row_no, "message": e.message} for e in skipped[:20]],
    }


# 模板 code → 影响的数据域（用于刷新“数据更新时间”）
_DOMAIN_MAP = {
    "budget": "sales",
    "sales_patch": "sales",
    "item_sales": "sales",
    "delivery_cost": "delivery",
    "delivery_settle": "delivery",
    "review": "review",
    "member_daily": "member",
    "member_level": "member",
    "member_key_account": "member",
    "wechat": "wechat",
}


def _touch_freshness(db: Session, template_code: str) -> None:
    """更新对应数据域的入仓时间与备注。

    备注用固定后缀标记“最近一次包含人工导入”，重复导入时不重复追加，保持文案幂等。
    """
    domain = _DOMAIN_MAP.get(template_code)
    if not domain:
        return
    row = db.get(MetaDataFreshness, domain)
    if row is not None:
        row.etl_time = datetime.now()
        suffix = "；最近一次包含人工导入"
        if not (row.note or "").endswith(suffix):
            row.note = f"{row.note}{suffix}"


# 清空范围：只清事实数据（看板所有指标都从这些表聚合），保留品牌/区域/门店/平台/菜品/活动等
# 维表、账号角色与口径字典。这样清空后看板仍有门店可筛、仍能正常打开，导入新数据即可看到
# “从 0 到有”的变化；若连维表一起清掉，页面会因缺少门店字典直接打不开。
_CLEAR_FACT_MODELS = (
    "FactSalesDaily", "FactDiscountDaily", "FactItemSalesDaily", "FactMemberDaily",
    "FactMemberTxnDaily", "FactMemberKeyMonthly", "FactDeliveryDaily",
    "FactDeliverySettleMonthly", "FactDeliveryCostItem", "FactBudgetMonthly",
    "FactReviewSnapshot", "FactWechatSnapshot", "EtlBatch",
)
# 与事实数据配套的状态/留痕表：清空后“待补/缺失/闭店”等异常标记与导入记录都会失效，
# 必须一并清理，否则看板仍显示旧异常、导入记录里也留着已不存在的批次。
_CLEAR_META_MODELS = (
    "MetaAnomaly", "MetaDqResult", "MetaSnapshot", "AppImportBatch",
    "AppExportAudit", "AppQueryAudit",
)


def clear_data(db: Session) -> dict:
    """清空全部事实数据与配套状态，保留维表与账号；返回各表清理行数。

    这是给“导入后看变化”用的重置入口：清空后看板数字归零/为空，再导入一份文件
    就能直观看到指标随导入而变化。维表（门店、品牌、平台…）必须保留，否则页面
    连筛选器都渲染不出来；账号与角色更不能动，否则调用方自己会被踢出。
    所有删除在同一事务里提交，避免清到一半失败留下半清空状态。
    """
    from app.models import app_meta, fact

    models = []
    for name in _CLEAR_FACT_MODELS:
        model = getattr(fact, name, None)
        if model is None:
            raise RuntimeError(f"清空范围引用了不存在的事实模型：{name}")
        models.append(model)
    for name in _CLEAR_META_MODELS:
        model = getattr(app_meta, name, None)
        if model is None:
            raise RuntimeError(f"清空范围引用了不存在的元数据模型：{name}")
        models.append(model)

    # 先按依赖关系相反顺序删（子表先删），避免外键约束报错；SQLAlchemy delete 不带 where 即清全表
    deleted: dict[str, int] = {}
    for model in reversed(models):
        result = db.execute(delete(model))
        deleted[model.__tablename__] = result.rowcount or 0
    db.commit()
    return {"deleted": deleted, "total": sum(deleted.values())}


def list_batches(db: Session, limit: int = 30) -> list[dict]:
    """最近导入批次记录（新→旧）。"""
    rows = db.execute(
        select(AppImportBatch).order_by(AppImportBatch.id.desc()).limit(limit)
    ).scalars().all()
    return [
        {
            "id": b.id,
            "batch_no": b.batch_no,
            "template_code": b.template_code,
            "template_name": b.template_name,
            "file_name": b.file_name,
            "user_name": b.user_name,
            "status": b.status,
            "total_rows": b.total_rows,
            "success_rows": b.success_rows,
            "failed_rows": b.failed_rows,
            "insert_rows": b.insert_rows,
            "update_rows": b.update_rows,
            "created_at": b.created_at.strftime("%Y-%m-%d %H:%M:%S") if b.created_at else "",
        }
        for b in rows
    ]
