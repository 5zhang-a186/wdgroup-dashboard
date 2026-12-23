"""演示数据生成脚本（确定性，可重复执行）。

用途：在没有真实数据源时，让整套接口与页面可以完整跑通并验收口径。
特点：
- 固定随机种子：同一份代码每次生成的数据完全一致，便于对账与复现问题。
- 刻意埋入真实场景：新店不可比、闭店、单日缺失、成本覆盖不足、结算缺失、拆分不一致。
- 字段口径与需求文档一致：实收=流水−优惠、净销售额扣商家优惠与退款、毛利率按覆盖订单计算。
- 门店清单来自商户中心「店铺管理」截图（2026-12-23）：拉蒂娜 23 家（1 家禁用）、乐意坊 4 家、CORTE 1 家、
  Latina Parrilla 2 家、@pizza 1 家（禁用）、超点 1 家（禁用）。禁用门店入库为 closed、不生成事实数据。

用法：
    cd backend
    python -m scripts.seed_demo_data            # 建表并写入（已有数据则跳过）
    python -m scripts.seed_demo_data --reset    # 先清空再写入
"""

from __future__ import annotations

import argparse
import calendar
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

# 允许直接以脚本方式运行
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, insert  # noqa: E402

from app.core.permissions import ROLES  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.models.app_meta import (  # noqa: E402
    AppRole,
    AppUser,
    AppUserScope,
    MetaAnomaly,
    MetaDataFreshness,
    MetaDqResult,
    MetaMetricDef,
)
from app.models.dim import (  # noqa: E402
    BridgeKeyAccount,
    DimActivity,
    DimBrand,
    DimItem,
    DimPlatform,
    DimRegion,
    DimStore,
    DimStorePlatform,
)
from app.models.fact import (  # noqa: E402
    EtlBatch,
    FactBudgetMonthly,
    FactDeliveryCostItem,
    FactDeliveryDaily,
    FactDeliverySettleMonthly,
    FactDiscountDaily,
    FactItemSalesDaily,
    FactMemberDaily,
    FactMemberKeyMonthly,
    FactMemberTxnDaily,
    FactReviewSnapshot,
    FactSalesDaily,
    FactWechatSnapshot,
)

DATA_START = date(2025, 1, 1)
DATA_END = date(2026, 12, 21)  # 数据截止日

# ---------------------------------------------------------------- 品牌与季节参数

BRANDS = [
    # brand_id, 中文名, 英文名, 配色, 客单价, 日均客流, 折扣率, 外卖占比, 食材成本率, 点评基准, 每多少客流产生1个新会员
    ("LATINA", "拉蒂娜", "Latina", "#C2410C", 188, 118, 0.160, 0.17, 0.34, 4.62, 45),
    ("ATORRE", "乐意坊", "Alla Torre", "#0F766E", 148, 104, 0.135, 0.22, 0.32, 4.50, 36),
    ("CORTE", "CORTE", "CORTE", "#B45309", 96, 176, 0.185, 0.27, 0.36, 4.42, 58),
    ("PARRILLA", "Latina Parrilla", "Latina Parrilla", "#7C3AED", 132, 92, 0.120, 0.14, 0.38, 4.55, 50),
    # 以下两个品牌在商户中心只有禁用门店（@pizza 阿拉城店、超点 CHAODIAN 杨浦店），
    # 看板保留品牌与门店档案以便历史数据可查，但不生成任何事实数据，页面只显示“无数据/闭店”
    ("ATPIZZA", "@pizza", "@pizza", "#0EA5E9", 68, 86, 0.150, 0.20, 0.30, 4.40, 60),
    ("CHAODIAN", "超点", "CHAODIAN", "#DC2626", 72, 96, 0.170, 0.22, 0.33, 4.35, 55),
]
BRAND_MAP = {b[0]: b for b in BRANDS}

REGIONS = [("R_HD", "华东"), ("R_HB", "华北"), ("R_HN", "华南"), ("R_XN", "西南")]
REGION_MAP = {r[0]: r[1] for r in REGIONS}

PLATFORMS = [
    # id, 名称, 佣金率, 每单商家承担配送费, 商家折扣率
    ("MT", "美团外卖", 0.180, 2.60, 0.140),
    ("ELM", "饿了么", 0.190, 2.45, 0.130),
    ("MINI", "自营小程序", 0.006, 3.20, 0.050),
]
PLATFORM_MAP = {p[0]: p for p in PLATFORMS}

# 门店名录数据来源：商户中心（vip.canqihulian.com）「店铺管理」页截图（2026-12-23 用户提供）。
# 该页只能看到：品牌分组、店铺名称（含字母简称）、8 位店铺ID、禁用状态。
# 城市/区域/开业日期/外卖平台开通情况/成本覆盖率在商户中心没有，属于待业务补齐的推算字段：
#   城市从店名括号内的地标推断（如“大悦城店/陆家嘴店”按上海，“铜仁店”按上海，“深业上城/海上世界”按深圳）；
#   区域按城市所在大区；开业日期用店序号错开，只影响演示数据的同比可比窗口；外卖平台默认美团+饿了么，
#   成本覆盖率默认 0.97~1.00。拿到真实开业日期或营业数据后应替换这些推算值。
#
# 门店编号规则沿用 S + 品牌2位序号 + 门店2位序号（见 README/口径说明）：
#   LATINA=01、ATORRE=02、CORTE=03、PARRILLA=04、ATPIZZA=05、CHAODIAN=06。
# 门店名的英文简称（如 XJH、LC）来自商户中心店铺名，保留在括号前的原始俗称中，便于与商户中心对照。
#
# 字段：编号、商户中心店铺名称、品牌、区域、城市、开业、闭店、体量、外卖平台、成本覆盖率、商户中心店铺ID。
# 额外约束：禁用门店（闭店）不生成事实数据，平台列表为空，体量 0，状态 closed；mch_store_id 为 None 表示商户中心被遮挡/未提供。
STORES_RAW = [
    # ---- 拉蒂娜 Latina（商户中心分组“拉蒂娜 Latina 23”，含禁用 1 家）
    ("S0101", "Latina 39Mall(东外39Mall店)", "LATINA", "R_HD", "上海", "2021-03-18", None, 1.15, ["MT", "ELM"], 0.99, "17977203"),
    ("S0102", "Latina GO(广州君超中心店)", "LATINA", "R_HN", "广州", "2022-01-12", None, 1.02, ["MT", "ELM"], 0.98, "62474635"),
    ("S0103", "Latina XJH(新六百店)", "LATINA", "R_HD", "上海", "2020-11-08", None, 1.22, ["MT", "ELM"], 1.00, "74955045"),
    ("S0104", "Latina LC(嘉悦天地店)", "LATINA", "R_HD", "上海", "2023-04-01", None, 1.06, ["MT", "ELM"], 0.97, "70811813"),
    ("S0105", "Latina NT(南通万象城店)", "LATINA", "R_HD", "南通", "2022-06-20", None, 0.96, ["MT"], 0.98, "99119882"),
    ("S0106", "Latina JC(大悦城店)", "LATINA", "R_HD", "上海", "2021-12-10", None, 1.00, ["MT", "ELM"], 0.96, "17492361"),
    ("S0107", "WD-group 环球餐厅", "LATINA", "R_HD", "上海", "2022-08-15", None, 1.10, ["MT", "ELM"], 0.99, "15659510"),
    ("S0108", "Latina EP(世博天地店)", "LATINA", "R_HD", "上海", "2026-04-20", None, 0.90, ["MT"], 0.95, "17356440"),
    ("S0109", "Latina QS(天安千树店)", "LATINA", "R_HD", "上海", "2022-09-09", None, 1.04, ["MT", "ELM"], 0.98, "74401414"),
    ("S0110", "Latina L+Mall(陆家嘴中心店)", "LATINA", "R_HD", "上海", "2021-05-11", None, 1.09, ["MT", "ELM"], 0.99, "23591387"),
    ("S0111", "Latina TS(大上海时代广场店)", "LATINA", "R_HD", "上海", "2020-08-08", None, 1.06, ["MT", "ELM"], 0.98, "91410585"),
    ("S0112", "Latina YP(杨浦店)", "LATINA", "R_HD", "上海", "2023-02-20", None, 0.98, ["MT", "ELM"], 0.97, "17445820"),
    ("S0113", "Latina IM(长宁国际店)", "LATINA", "R_HD", "上海", "2022-03-15", None, 1.00, ["MT"], 0.97, "76454401"),
    ("S0114", "Latina LJZ(陆家嘴店)", "LATINA", "R_HD", "上海", "2021-07-07", None, 1.08, ["MT", "ELM"], 0.98, "94848931"),
    ("S0115", "Latina ZJ(长泰广场店)", "LATINA", "R_HD", "上海", "2023-06-18", None, 0.97, ["MT", "ELM"], 0.97, "40701390"),
    ("S0116", "Latina BY(碧云里店)", "LATINA", "R_HD", "上海", "2022-10-22", None, 0.95, ["MT"], 0.97, "12637440"),
    ("S0117", "Latina ALT(阿拉城店)", "LATINA", "R_HD", "上海", "2024-03-08", None, 0.97, ["MT", "ELM"], 0.96, "17781440"),
    ("S0118", "Latina TRL(铜仁店)", "LATINA", "R_HD", "上海", "2021-11-11", None, 1.01, ["MT", "ELM"], 0.98, "42204013"),
    ("S0119", "Latina UH(深业上城店)", "LATINA", "R_HN", "深圳", "2022-12-01", None, 1.03, ["MT", "ELM"], 0.98, "16253615"),
    # 禁用：商户中心页面标注【禁用】且店铺ID被遮挡，按用户决定入库为停用，店铺ID 留空待补
    ("S0120", "Latina SZ(深圳海上世界店)", "LATINA", "R_HN", "深圳", "2021-09-10", "2026-11-30", 0.0, [], 0.0, None),
    ("S0121", "Latina WFJ(王府井店)", "LATINA", "R_HD", "上海", "2021-04-02", None, 1.00, ["MT", "ELM"], 0.98, "90386126"),
    ("S0122", "Latina JD(金地店)", "LATINA", "R_HD", "上海", "2022-07-19", None, 0.98, ["MT"], 0.97, "74817440"),
    ("S0123", "Latina GS(宫舍店)", "LATINA", "R_HD", "上海", "2023-10-15", None, 0.96, ["MT", "ELM"], 0.97, "92880947"),

    # ---- 乐意坊 Alla Torre（4 家，全部在营）
    ("S0201", "Alla Torre SZ(深圳海上世界店)", "ATORRE", "R_HN", "深圳", "2022-05-05", None, 1.00, ["MT", "ELM"], 0.98, "85601480"),
    ("S0202", "Alla Torre LJZ(陆家嘴店)", "ATORRE", "R_HD", "上海", "2020-06-30", None, 1.07, ["MT", "ELM"], 0.99, "74408921"),
    ("S0203", "Alla Torre ZJ(长泰广场店)", "ATORRE", "R_HD", "上海", "2023-02-14", None, 0.98, ["MT", "ELM"], 0.97, "97251469"),
    ("S0204", "Alla Torre BG(缤谷店)", "ATORRE", "R_HD", "上海", "2021-10-22", None, 1.02, ["MT", "ELM"], 0.98, "62296529"),

    # ---- CORTE（1 家，在营）
    ("S0301", "CORTE 火焰牛排馆", "CORTE", "R_HD", "上海", "2021-07-07", None, 1.10, ["MT", "ELM", "MINI"], 0.99, "78636643"),

    # ---- Latina Parrilla（2 家，全部在营）
    ("S0401", "Latina Parrilla LG(临港店)", "PARRILLA", "R_HD", "上海", "2023-07-21", None, 0.94, ["MT"], 0.97, "47445519"),
    ("S0402", "Parrilla BG(缤谷店)", "PARRILLA", "R_HD", "上海", "2022-12-01", None, 1.00, ["MT", "ELM"], 0.98, "40144820"),

    # ---- @pizza（1 家，禁用）与 超点 CHAODIAN（1 家，禁用）：保留品牌与门店档案，不生成事实数据
    ("S0501", "@pizza ALT(阿拉城店)", "ATPIZZA", "R_HD", "上海", "2022-06-06", "2026-11-30", 0.0, [], 0.0, "87555564"),
    ("S0601", "超点 CHAODIAN(杨浦店)", "CHAODIAN", "R_HD", "上海", "2022-09-01", "2026-11-30", 0.0, [], 0.0, "44012184"),
]
STORE_MCH_ID = {s[0]: s[10] for s in STORES_RAW}
# 在营门店（会有演示事实数据的门店）；禁用门店在库但无任何事实数据
ACTIVE_STORES = [s for s in STORES_RAW if not s[6]]

# 特殊场景（用于验收“不适用/待补/缺失/拆分不一致”）：编号均指向在营门店，且该门店具备对应平台
MISSING_DAYS = {"S0202": [date(2026, 12, 18)]}              # 乐意坊陆家嘴店 当日缺数据
SETTLE_MISSING = {"S0204": ["ELM"]}                          # 乐意坊缤谷店 饿了么结算未回传
DELIVERY_SINCE = {"S0401": {"MT": date(2026, 12, 5)}}        # 临港店 美团 12-05 才开通
LOW_COST_STORES = {"S0105", "S0401"}                         # 成本覆盖率异常低（用于“待补”验收）
ANOMALY_SPLIT_STORE = "S0103"                                # 拆分不一致异常门店（新六百店）
ANOMALY_CLOSED_STORE = "S0120"                               # 闭店异常门店（拉蒂娜 深圳海上世界）

SEASON = {1: 1.04, 2: 0.90, 3: 0.97, 4: 1.00, 5: 1.06, 6: 1.01,
          7: 1.00, 8: 1.04, 9: 0.97, 10: 1.09, 11: 1.02, 12: 1.13}
WEEKDAY = [1.12, 0.86, 0.84, 0.87, 0.94, 1.16, 1.22]  # 周一..周日

DISCOUNT_MIX = [
    ("会员折扣", 0.38, "merchant"),
    ("优惠券", 0.25, "merchant"),
    ("外卖活动", 0.12, "merchant"),
    ("平台补贴", 0.12, "platform"),
    ("政府补贴", 0.03, "government"),
    ("其他", 0.10, "merchant"),
]


# ---------------------------------------------------------------- 确定性随机


def _hash(text: str) -> int:
    """FNV-1a 32 位散列，保证跨平台一致。"""
    value = 2166136261
    for char in text:
        value ^= ord(char)
        value = (value * 16777619) & 0xFFFFFFFF
    return value


def rand(key: str) -> float:
    """由字符串得到 [0,1) 的确定性随机数。"""
    value = _hash(key)
    value ^= (value << 13) & 0xFFFFFFFF
    value ^= value >> 17
    value ^= (value << 5) & 0xFFFFFFFF
    return (value & 0xFFFFFFFF) / 4294967296


def noise(key: str, amplitude: float) -> float:
    """[-amplitude, amplitude] 的对称噪声。"""
    return (rand(key) * 2 - 1) * amplitude


def store_growth(store_id: str) -> float:
    """门店级同比系数：让同比有升有降，便于验证“下滑门店”问答。"""
    return 0.05 + (rand(f"gr-{store_id}") - 0.42) * 0.28


# ---------------------------------------------------------------- 商品与活动


def build_items() -> list[dict]:
    """生成商品/套餐目录。拉蒂娜套餐分档、餐段、成人/儿童。"""
    rows: list[dict] = []
    latina_sets = [("传统", 128, 26), ("经典", 168, 20), ("豪华", 228, 12), ("甄选", 328, 6)]
    for sub, base_price, _weight in latina_sets:
        for meal in ("午市", "晚市"):
            for audience in ("成人", "儿童"):
                price = round(base_price * (1.08 if meal == "晚市" else 1) * (0.55 if audience == "儿童" else 1))
                rows.append({
                    "item_id": f"L-{sub}-{meal}-{audience}",
                    "item_name": f"{sub}套餐·{meal}·{audience}",
                    "brand_id": "LATINA",
                    "item_type": "set",
                    "category": "套餐",
                    "sub_category": sub,
                    "meal_period": meal,
                    "audience": audience,
                    "price": price,
                    "weight": _weight * (0.5 if audience == "儿童" else 1) * (1.15 if meal == "午市" else 0.85),
                })

    dishes = {
        "LATINA": [
            ("前菜", "帕尔玛火腿拼盘", 68, 16), ("前菜", "香煎带子", 78, 12),
            ("意面", "黑松露宽面", 98, 15), ("意面", "海鲜意面", 88, 13),
            ("主菜", "战斧牛排", 298, 7), ("主菜", "香草烤鸡", 158, 10),
            ("酒水", "招牌红酒（杯）", 58, 14), ("酒水", "气泡水", 28, 11),
        ],
        "ATORRE": [
            ("前菜", "凯撒沙拉", 48, 14), ("前菜", "冷切拼盘", 68, 10),
            ("意面", "奶油培根面", 68, 16), ("意面", "番茄海鲜面", 78, 12),
            ("披萨", "玛格丽特披萨", 78, 15), ("披萨", "帕尔玛火腿披萨", 98, 9),
            ("甜品", "提拉米苏", 42, 13), ("甜品", "意式奶冻", 36, 8),
            ("饮品", "意式浓缩", 26, 12), ("饮品", "气泡水", 28, 11),
            ("套餐", "双人分享套餐", 268, 7), ("套餐", "家庭套餐", 398, 4),
        ],
        "CORTE": [
            ("烤串", "招牌羊肉串", 12, 26), ("烤串", "烤鸡翅", 16, 20),
            ("烤串", "烤蔬菜拼盘", 28, 12), ("烤串", "烤牛肉粒", 38, 10),
            ("主食", "烤饼", 12, 18), ("主食", "铁板炒饭", 32, 14),
            ("小食", "毛豆", 18, 12), ("小食", "凉拌黄瓜", 16, 10),
            ("饮品", "酸梅汤", 16, 16), ("饮品", "啤酒", 18, 15),
            ("套餐", "双人烤串套餐", 168, 9), ("套餐", "四人聚餐套餐", 328, 6),
        ],
        "PARRILLA": [
            ("拼盘", "PARRILLA 混合烤肉", 268, 14), ("拼盘", "西冷牛排", 228, 11),
            ("拼盘", "烤鸡拼盘", 168, 9), ("配菜", "烤时蔬", 38, 12),
            ("配菜", "薯角", 32, 10), ("配菜", "南美沙拉", 42, 8),
            ("酒水", "马尔贝克红葡萄酒", 128, 7), ("酒水", "精酿啤酒", 48, 12),
            ("套餐", "双人烤肉套餐", 398, 8), ("套餐", "四人派对套餐", 688, 5),
        ],
    }
    for brand_id, items in dishes.items():
        for index, (category, name, price, weight) in enumerate(items, start=1):
            rows.append({
                "item_id": f"{brand_id[0]}-{index}",
                "item_name": name,
                "brand_id": brand_id,
                "item_type": "set" if category == "套餐" else "dish",
                "category": category,
                "sub_category": category,
                "meal_period": "",
                "audience": "",
                "price": price,
                "weight": float(weight),
            })
    return rows


ACTIVITIES = [
    ("A2026111501", "黑松露季", "LATINA", date(2026, 11, 15), date(2026, 12, 15), "全渠道", None, "商家承担 70%", 0.11),
    ("A2026110102", "工作日午市第二份半价", "CORTE", date(2026, 11, 1), date(2026, 11, 30), "到店", None, "商家承担 100%", 0.08),
    ("A2026120103", "美团满 100 减 25", "ATORRE", date(2026, 12, 1), date(2026, 12, 20), "外卖", "MT", "平台承担 60%", 0.14),
    ("A2026121004", "双旦套餐预售", "PARRILLA", date(2026, 12, 10), date(2026, 12, 31), "全渠道", None, "商家与平台各半", 0.09),
]

KEY_ACCOUNTS = [
    ("M****2187", "LATINA", "S0103", 46800, 9),
    ("M****3902", "LATINA", "S0101", 38600, 8),
    ("M****7741", "LATINA", "S0110", 31200, 7),
    ("M****1256", "ATORRE", "S0202", 27400, 8),
    ("M****8830", "ATORRE", "S0201", 22800, 7),
    ("M****4419", "CORTE", "S0301", 19600, 11),
    ("M****6673", "LATINA", "S0114", 17300, 10),
    ("M****2084", "LATINA", "S0122", 12400, 6),
    ("M****5391", "PARRILLA", "S0402", 21600, 6),
    ("M****9062", "PARRILLA", "S0401", 15900, 5),
]

METRICS = [
    ("M01", "流水（应收）", "Σ 应收金额", "gross_amount", "", "元", 2, "门店×日", "运营后台营业数据", "T+1", "源缺失标记缺失，不补 0", "confirmed"),
    ("M02", "优惠金额", "Σ 优惠行金额", "discount_amount", "", "元", 2, "门店×日", "折扣明细", "T+1", "补贴不可区分时标待补", "confirmed"),
    ("M03", "实收", "流水 − 优惠金额", "gross_amount", "discount_amount", "元", 2, "门店×日", "运营后台", "T+1", "退款冲减口径待确认", "confirmed"),
    ("M04", "折扣率", "优惠金额 ÷ 流水", "discount_amount", "gross_amount", "%", 1, "门店×日", "折扣明细+映射", "T+1", "流水=0 显示 —", "confirmed"),
    ("M05", "客流", "到店消费人次", "guest_count", "", "人次", 0, "门店×日", "运营后台", "T+1", "外卖不计入", "confirmed"),
    ("M06", "人均消费", "实收 ÷ 客流", "net_amount", "guest_count", "元", 2, "门店×日", "派生", "T+1", "客流=0 显示 —", "confirmed"),
    ("M07", "新增会员", "按会员 ID 去重新增", "new_members", "", "人", 0, "门店×日", "会员系统", "T+1", "归属门店口径待确认", "confirmed"),
    ("M08", "外卖营收占比", "外卖营业额 ÷（堂食实收＋外卖营业额）", "delivery_revenue", "net_amount+delivery_revenue", "%", 1, "门店×月", "后台+平台报表", "T+1", "未开通显示不适用", "confirmed"),
    ("M09", "预算完成率", "实收 ÷ 预算实收", "net_amount", "budget_amount", "%", 1, "门店×月", "财务预算", "月", "未下发显示未下发", "pending_finance"),
    ("M10", "毛利率", "毛利额 ÷ 净销售额（覆盖订单）", "gross_profit", "net_sales_covered", "%", 1, "门店×平台×月", "成本表+订单商品", "T+1", "缺成本标待补并报覆盖率", "pending_finance"),
    ("M11", "扣费后贡献率", "贡献额 ÷ 净销售额（已结算）", "contribution", "net_sales_settled", "%", 1, "门店×平台×月", "平台结算明细", "按结算周期", "缺佣金/配送费标待补", "pending_finance"),
]


# ---------------------------------------------------------------- 生成逻辑


def store_day(store: dict, day: date) -> dict | None:
    """计算单店单日事实；返回 None 表示该日无营业数据。"""
    if day < store["open_date"]:
        return None
    if store["close_date"] and day > store["close_date"]:
        return None
    if day in MISSING_DAYS.get(store["store_id"], []):
        return {"missing": True}

    brand = BRAND_MAP[store["brand_id"]]
    key = f"{store['store_id']}|{day.isoformat()}"
    season = SEASON[day.month]
    weekday = WEEKDAY[day.weekday()]
    trend = (1 + store_growth(store["store_id"])) if day.year == 2026 else 1.0

    activity = next(
        (a for a in ACTIVITIES if a[2] == store["brand_id"] and a[3] <= day <= a[4]), None
    )
    uplift = 1 + activity[8] if activity else 1.0

    guests = max(6, round(brand[5] * store["scale"] * season * weekday * trend * uplift * (1 + noise(f"{key}-g", 0.12))))
    party = 2.4 + rand(f"{key}-p") * 0.7
    orders = max(3, round(guests / party))
    ticket = brand[4] * (1 + noise(f"{key}-t", 0.08)) * (1 + (store["scale"] - 1) * 0.2)
    gross = round(guests * ticket)
    discount_rate = min(0.42, max(0.03, brand[6] * (1 + noise(f"{key}-d", 0.16)) + (0.02 if activity else 0)))
    discount = round(gross * discount_rate)
    net = gross - discount

    categories = []
    for index, (name, weight, bearer) in enumerate(DISCOUNT_MIX):
        share = weight * (1 + noise(f"{key}-dm{index}", 0.35))
        categories.append((name, round(discount * share), bearer))

    # 外卖：按平台分摊
    delivery_rows = []
    if store["platforms"]:
        share = min(0.55, max(0, brand[7] * (1 + noise(f"{key}-s", 0.18)) * (1.12 if day.weekday() >= 5 else 1) * (1 + (activity[8] * 0.6 if activity else 0))))
        total_delivery = round(net * share)
        weights = []
        for pid in store["platforms"]:
            since = DELIVERY_SINCE.get(store["store_id"], {}).get(pid)
            weights.append(0.0 if since and day < since else 1 + rand(f"{key}-w-{pid}") * 0.6)
        weight_sum = sum(weights)
        if weight_sum > 0:
            for pid, weight in zip(store["platforms"], weights):
                if weight <= 0:
                    continue
                platform = PLATFORM_MAP[pid]
                revenue = round(total_delivery * weight / weight_sum)
                if revenue <= 0:
                    continue
                platform_orders = max(1, round(revenue / (brand[4] * 0.66)))
                merchant_discount = round(revenue * platform[4] * (1 + noise(f"{key}-md-{pid}", 0.2)))
                subsidy = round(revenue * (0.02 + rand(f"{key}-sp-{pid}") * 0.03))
                refund = round(revenue * (0.005 + rand(f"{key}-rf-{pid}") * 0.01))
                net_sales = revenue - merchant_discount - refund + round(subsidy * 0.4)

                coverage = store["cost_coverage"]
                orders_covered = round(platform_orders * coverage)
                net_sales_covered = round(net_sales * coverage)
                food_cost = round(net_sales_covered * brand[8] * (1 + noise(f"{key}-f-{pid}", 0.06)))
                pack_cost = round(orders_covered * (1.2 + rand(f"{key}-pk-{pid}") * 0.8))

                settle_missing = pid in SETTLE_MISSING.get(store["store_id"], [])
                commission = None if settle_missing else round(revenue * platform[2])
                ship_fee = None if settle_missing else round(platform_orders * platform[3])

                delivery_rows.append({
                    "store_id": store["store_id"],
                    "platform_id": pid,
                    "biz_date": day,
                    "revenue": revenue,
                    "orders": platform_orders,
                    "merchant_discount": merchant_discount,
                    "platform_subsidy": subsidy,
                    "refund_amount": refund,
                    "net_sales": net_sales,
                    "net_sales_covered": net_sales_covered,
                    "orders_covered": orders_covered,
                    "food_cost": food_cost,
                    "pack_cost": pack_cost,
                    "commission": commission,
                    "ship_fee": ship_fee,
                    "data_status": "ok",
                })

    new_members = max(0, round(guests / brand[10] * (1 + noise(f"{key}-mn", 0.55))))
    return {
        "missing": False,
        "gross": gross,
        "discount": discount,
        "net": net,
        "guests": guests,
        "orders": orders,
        "categories": categories,
        "delivery": delivery_rows,
        "new_members": new_members,
        "txn_count": round(guests * 0.28),
        "txn_amount": round(net * 0.30),
        "stored_amount": round(net * 0.10),
        "stored_refund": round(net * 0.002),
    }


def generate() -> dict[str, list]:
    """生成全部演示数据，返回按表名分组的行列表。"""
    items = build_items()
    items_by_brand: dict[str, list[dict]] = {}
    for item in items:
        items_by_brand.setdefault(item["brand_id"], []).append(item)

    stores = []
    for sid, name, brand_id, region_id, city, open_date, close_date, scale, platforms, coverage, _mch_id in STORES_RAW:
        stores.append({
            "store_id": sid,
            "store_name": name,
            "brand_id": brand_id,
            "region_id": region_id,
            "city": city,
            "open_date": date.fromisoformat(open_date),
            "close_date": date.fromisoformat(close_date) if close_date else None,
            "scale": scale,
            "platforms": platforms,
            "cost_coverage": coverage,
        })

    data: dict[str, list] = {k: [] for k in (
        "sales", "discount", "items", "members", "delivery", "settle", "budget",
        "reviews", "wechat", "key_monthly", "member_txn", "cost_items", "anomalies",
    )}

    day = DATA_START
    months_sales: dict[tuple[str, str], dict] = {}
    months_delivery: dict[tuple[str, str, str], dict] = {}

    while day <= DATA_END:
        month = day.strftime("%Y-%m")
        for store in stores:
            # 禁用/闭店门店（close_date 早于数据截止日）在商户中心已无经营，不为它们生成任何事实数据：
            # 这是商户中心“禁用”语义在看板里的落地，避免停用门店贡献流水/点评/会员快照
            if store["close_date"] and store["close_date"] < DATA_END:
                continue
            result = store_day(store, day)
            if result is None:
                continue
            if result.get("missing"):
                data["sales"].append({
                    "store_id": store["store_id"], "biz_date": day,
                    "gross_amount": 0, "discount_amount": 0, "net_amount": 0,
                    "guest_count": 0, "order_count": 0, "data_status": "missing",
                    "etl_batch_id": f"B{day.strftime('%Y%m%d')}",
                })
                continue

            data["sales"].append({
                "store_id": store["store_id"], "biz_date": day,
                "gross_amount": result["gross"], "discount_amount": result["discount"],
                "net_amount": result["net"], "guest_count": result["guests"],
                "order_count": result["orders"], "data_status": "ok",
                "etl_batch_id": f"B{day.strftime('%Y%m%d')}",
            })

            for name, amount, bearer in result["categories"]:
                data["discount"].append({
                    "store_id": store["store_id"], "biz_date": day,
                    "discount_category": name, "amount": amount, "bearer": bearer,
                })

            data["members"].append({
                "store_id": store["store_id"], "biz_date": day,
                "new_members": result["new_members"],
                "active_members": round(result["guests"] * 0.22),
                "repeat_members": round(result["guests"] * 0.09),
                "txn_count": result["txn_count"],
                "txn_amount": result["txn_amount"],
                "stored_amount": result["stored_amount"],
                "stored_refund": result["stored_refund"],
            })

            # 商品销售：每日取 4 个商品按权重分摊实收
            brand_items = items_by_brand[store["brand_id"]]
            picked = sorted(
                brand_items,
                key=lambda it: rand(f"{store['store_id']}-{day}-{it['item_id']}"),
            )[:4]
            weight_sum = sum(it["weight"] for it in picked) or 1
            for item in picked:
                amount = round(result["net"] * 0.75 * item["weight"] / weight_sum)
                if amount <= 0:
                    continue
                qty = round(amount / item["price"], 2) if item["price"] else 0
                data["items"].append({
                    "store_id": store["store_id"], "item_id": item["item_id"],
                    "biz_date": day, "meal_period": item["meal_period"] or "",
                    "qty": qty, "amount": amount,
                })

            for row in result["delivery"]:
                data["delivery"].append(row)
                key = (row["store_id"], row["platform_id"], month)
                bucket = months_delivery.setdefault(key, {"revenue": 0.0, "orders": 0, "commission": 0.0,
                                                          "ship": 0.0, "net": 0.0, "missing": False})
                bucket["revenue"] += row["revenue"]
                bucket["orders"] += row["orders"]
                if row["commission"] is None:
                    bucket["missing"] = True
                else:
                    bucket["commission"] += row["commission"]
                    bucket["ship"] += row["ship_fee"]
                    bucket["net"] += row["net_sales_covered"]

            key = (store["store_id"], month)
            bucket = months_sales.setdefault(key, {"net": 0.0})
            bucket["net"] += result["net"]

        day += timedelta(days=1)

    # 结算月度表
    for (store_id, platform_id, month), bucket in months_delivery.items():
        data["settle"].append({
            "store_id": store_id, "platform_id": platform_id, "month": month,
            "commission": round(bucket["commission"], 2),
            "ship_fee": round(bucket["ship"], 2),
            "net_sales_settled": round(bucket["net"], 2),
            "settle_status": "missing" if bucket["missing"] else "ok",
        })

    # 预算：按实收口径的月度目标（含 10% 增长要求）
    for (store_id, month), bucket in months_sales.items():
        data["budget"].append({
            "store_id": store_id, "month": month,
            "budget_amount": round(bucket["net"] * 1.10, 2),
            "caliber": "net_amount",
        })

    # 点评与公众号：2026 年每月快照
    for month_index in range(1, 13):
        snapshot = date(2026, month_index, calendar.monthrange(2026, month_index)[1])
        if snapshot > DATA_END:
            snapshot = DATA_END
        for store in stores:
            # 禁用/闭店门店不生成点评快照（与“无事实数据”一致）
            if store["close_date"] and store["close_date"] < DATA_END:
                continue
            if store["open_date"] > snapshot:
                continue
            brand = BRAND_MAP[store["brand_id"]]
            key = f"rv-{store['store_id']}-{month_index}"
            rating = min(4.85, max(3.85, brand[9] + noise(f"{key}-r", 0.09)))
            reviews = round(60 + rand(f"{key}-n") * 110)
            bad_rate = min(0.24, max(0.03, 0.07 + rand(f"{key}-b") * 0.09))
            bad = round(reviews * bad_rate)
            t = rand(f"{key}-t")
            theme_weights = {
                "service": 0.24 + t * 0.08, "env": 0.20 + t * 0.05,
                "taste": 0.19 + (1 - t) * 0.06, "wait": 0.15 + t * 0.04,
                "price": 0.12 + (1 - t) * 0.03,
            }
            counts = {k: round(bad * v) for k, v in theme_weights.items()}
            counts["other"] = max(0, bad - sum(counts.values()))
            data["reviews"].append({
                "store_id": store["store_id"], "snapshot_date": snapshot,
                "rating": round(rating, 2),
                "dim_service": round(min(4.95, max(3.6, rating + noise(f"{key}-ds", 0.12))), 2),
                "dim_env": round(min(4.95, max(3.6, rating + noise(f"{key}-de", 0.12))), 2),
                "dim_taste": round(min(4.95, max(3.6, rating + noise(f"{key}-dt", 0.12))), 2),
                "review_count": reviews, "bad_count": bad,
                "bad_service": counts["service"], "bad_env": counts["env"], "bad_taste": counts["taste"],
                "bad_wait": counts["wait"], "bad_price": counts["price"], "bad_other": counts["other"],
                "collect_count": round(1200 + rand(f"cl-{store['store_id']}") * 5200 + month_index * 45),
                "checkin_count": round(300 + rand(f"ck-{store['store_id']}") * 1800 + month_index * 18),
            })

    for brand_id, brand in BRAND_MAP.items():
        if brand_id in {"ATPIZZA", "CHAODIAN"}:
            continue  # 禁用门店品牌不生成公众号快照
        for month_index in range(1, 13):
            snapshot = date(2026, month_index, calendar.monthrange(2026, month_index)[1])
            if snapshot > DATA_END:
                snapshot = DATA_END
            # 公众号新粉基数沿用演示值，不做精确校准（商户中心无公众号数据）
            base = {"LATINA": 760, "ATORRE": 620, "CORTE": 540, "PARRILLA": 380}.get(brand_id, 0)
            new_follow = max(0, round(base * (1 + noise(f"wf-{brand_id}-{month_index}", 0.28))))
            unfollow = round(new_follow * (0.52 + rand(f"wu-{brand_id}-{month_index}") * 0.22))
            data["wechat"].append({
                "brand_id": brand_id, "snapshot_date": snapshot,
                "new_follow": new_follow, "unfollow": unfollow,
                "total_follow": round(base * 18 + rand(f"wt-{brand_id}") * 4000),
            })

    # 重点账户：近 24 个月
    for member_id, brand_id, store_id, base_amount, base_visits in KEY_ACCOUNTS:
        cursor = date(2025, 1, 1)
        while cursor <= DATA_END:
            month = cursor.strftime("%Y-%m")
            amount = round(base_amount * (1 + noise(f"ka-{member_id}-{month}", 0.18)))
            visits = max(1, round(base_visits * (1 + noise(f"kav-{member_id}-{month}", 0.2))))
            data["key_monthly"].append({
                "member_id": member_id, "month": month, "store_id": store_id,
                "brand_id": brand_id, "visits": visits, "amount": amount,
                "set_qty": max(1, round(amount / 2200)),
            })
            cursor = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)

    # 会员消费明细样本（12 月，用于等级结构与个人粒度下钻演示）
    levels = ["黑金", "金卡", "银卡", "普通"]
    for store in stores:
        if store["close_date"] and store["close_date"] < DATA_END:
            continue
        for day_offset in range(1, 22):
            biz_date = date(2026, 12, day_offset)
            for index in range(6):
                member_id = f"M{(store['store_id'][1:] + str(index)).rjust(6, '0')}"
                level = levels[int(rand(f"lv-{member_id}") * len(levels)) % len(levels)]
                data["member_txn"].append({
                    "member_id": member_id, "store_id": store["store_id"], "biz_date": biz_date,
                    "txn_count": 1, "txn_amount": round(80 + rand(f"ma-{member_id}-{biz_date}") * 620, 2),
                    "stored_amount": round(rand(f"ms-{member_id}-{biz_date}") * 300, 2),
                    "level": level,
                })

    # 订单商品成本样本（12 月外卖订单下钻）
    for store in stores:
        if store["close_date"] and store["close_date"] < DATA_END:
            continue
        if not store["platforms"]:
            continue
        for index in range(3):
            day_offset = 1 + index * 5
            biz_date = date(2026, 12, day_offset)
            item = items_by_brand[store["brand_id"]][index % len(items_by_brand[store["brand_id"]])]
            amount = round(item["price"] * (1 + rand(f"ci-{store['store_id']}-{index}") * 0.5), 2)
            covered = rand(f"cc-{store['store_id']}-{index}") < store["cost_coverage"]
            data["cost_items"].append({
                "order_id": f"ORD{store['store_id']}{day_offset:02d}{index}",
                "item_id": item["item_id"], "store_id": store["store_id"],
                "platform_id": store["platforms"][0], "biz_date": biz_date,
                "qty": 1, "amount": amount,
                "food_cost": round(amount * BRAND_MAP[store["brand_id"]][8], 2) if covered else None,
                "pack_cost": 1.5 if covered else None,
                "cost_version": "m2026",
            })

    # 异常清单
    data["anomalies"] = [
        {"biz_date": date(2026, 12, 18), "store_id": "S0202", "anomaly_type": "缺失", "level": "err",
         "detail": "营业数据源未回传当日数据（已阻断当日发布）"},
        {"biz_date": date(2026, 12, 15), "store_id": ANOMALY_SPLIT_STORE, "anomaly_type": "拆分不一致", "level": "mismatch",
         "detail": "优惠分类明细合计与优惠金额差 2.1%，两侧数值均保留"},
        {"biz_date": None, "store_id": ANOMALY_CLOSED_STORE, "anomaly_type": "闭店", "level": "closed",
         "detail": "2026-11-30 起商户中心禁用，本期无营业数据，同比已排除"},
        {"biz_date": None, "store_id": "S0105", "anomaly_type": "待补", "level": "warn",
         "detail": "食材成本覆盖率 62%，毛利率仅覆盖部分订单"},
        {"biz_date": None, "store_id": "S0204", "anomaly_type": "待补", "level": "warn",
         "detail": "饿了么结算明细未回传，佣金与配送费缺失，扣费后贡献率为待补"},
    ]
    return data


# ---------------------------------------------------------------- 写库


def seed(reset: bool = False) -> None:
    """建表并写入演示数据。"""
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    try:
        if reset:
            for model in (
                FactSalesDaily, FactDiscountDaily, FactItemSalesDaily, FactMemberDaily,
                FactMemberTxnDaily, FactMemberKeyMonthly, FactDeliveryDaily,
                FactDeliverySettleMonthly, FactDeliveryCostItem, FactBudgetMonthly,
                FactReviewSnapshot, FactWechatSnapshot, EtlBatch, MetaAnomaly, MetaDqResult,
                MetaDataFreshness, MetaMetricDef, BridgeKeyAccount, DimActivity, DimItem,
                DimStorePlatform, DimStore, DimPlatform, DimRegion, DimBrand,
                AppUserScope, AppUser, AppRole,
            ):
                session.execute(delete(model))
            # 补充清理：导入批次/导出审计/问数审计/快照表不属于演示数据模型常量但同样引用旧门店或旧期间，
            # 重置时一并清空，避免旧门店编号残留造成“换了门店但历史还查得到”的错觉
            from app.models.app_meta import AppExportAudit, AppImportBatch, AppQueryAudit, MetaSnapshot
            for model in (AppImportBatch, AppExportAudit, AppQueryAudit, MetaSnapshot):
                session.execute(delete(model))
            session.commit()

        if session.query(DimBrand).count() > 0:
            print("检测到已有数据，跳过写入。需要重建请加 --reset")
            return

        print("生成基础维度…")
        session.execute(insert(DimBrand), [
            {"brand_id": b[0], "brand_name": b[1], "brand_name_en": b[2], "color": b[3], "sort_no": i}
            for i, b in enumerate(BRANDS, start=1)
        ])
        session.execute(insert(DimRegion), [
            {"region_id": r[0], "region_name": r[1], "sort_no": i}
            for i, r in enumerate(REGIONS, start=1)
        ])
        session.execute(insert(DimPlatform), [
            {"platform_id": p[0], "platform_name": p[1], "commission_rate": p[2], "ship_fee_per_order": p[3]}
            for p in PLATFORMS
        ])

        stores = generate_store_rows()
        session.execute(insert(DimStore), stores)
        session.execute(insert(DimStorePlatform), [
            {"store_id": s[0], "platform_id": pid, "enabled": True,
             "start_date": date.fromisoformat(s[5]), "end_date": None}
            for s in STORES_RAW
            if not s[6]  # 禁用门店不建立平台开通关系
            for pid in s[8]
        ])

        items = build_items()
        session.execute(insert(DimItem), [
            {k: v for k, v in item.items() if k != "weight"} for item in items
        ])
        session.execute(insert(DimActivity), [
            {"activity_id": a[0], "activity_name": a[1], "brand_id": a[2], "start_date": a[3], "end_date": a[4],
             "channel": a[5], "platform_id": a[6], "bearer": a[7], "expected_uplift": a[8]}
            for a in ACTIVITIES
        ])

        print("生成事实数据（约 24 个月，可能需要十几秒）…")
        data = generate()

        for table_name, model, chunk_size in (
            ("sales", FactSalesDaily, 5000),
            ("discount", FactDiscountDaily, 5000),
            ("items", FactItemSalesDaily, 5000),
            ("members", FactMemberDaily, 5000),
            ("delivery", FactDeliveryDaily, 5000),
            ("settle", FactDeliverySettleMonthly, 2000),
            ("budget", FactBudgetMonthly, 2000),
            ("reviews", FactReviewSnapshot, 2000),
            ("wechat", FactWechatSnapshot, 500),
            ("key_monthly", FactMemberKeyMonthly, 2000),
            ("member_txn", FactMemberTxnDaily, 5000),
            ("cost_items", FactDeliveryCostItem, 2000),
            ("anomalies", MetaAnomaly, 500),
        ):
            rows = data[table_name]
            for start in range(0, len(rows), chunk_size):
                session.execute(insert(model), rows[start:start + chunk_size])
            print(f"  {table_name}: {len(rows)} 行")
        session.commit()

        print("写入元数据、账号与审计…")
        session.execute(insert(BridgeKeyAccount), [
            {"member_id": m[0], "month": f"2026-{month:02d}", "store_id": m[2], "brand_id": m[1]}
            for m in KEY_ACCOUNTS for month in range(1, 13)
        ])
        session.execute(insert(MetaMetricDef), [
            {"metric_code": m[0], "metric_name": m[1], "formula": m[2], "numerator": m[3], "denominator": m[4],
             "unit": m[5], "precision": m[6], "grain": m[7], "source": m[8], "refresh": m[9],
             "missing_rule": m[10], "status": m[11], "version": "v1.0"}
            for m in METRICS
        ])
        session.execute(insert(MetaDataFreshness), [
            {"data_domain": "sales", "domain_name": "营业数据",
             "latest_biz_date": DATA_END, "etl_time": datetime(2026, 12, 21, 6, 40), "note": "T+1 入仓，来源：运营后台营业数据"},
            {"data_domain": "member", "domain_name": "会员数据",
             "latest_biz_date": DATA_END, "etl_time": datetime(2026, 12, 21, 7, 5), "note": "T+1，按注册门店归属，会员 ID 去重"},
            {"data_domain": "delivery", "domain_name": "外卖结算",
             "latest_biz_date": DATA_END, "etl_time": datetime(2026, 12, 20, 23, 10), "note": "按平台结算周期回传，饿了么 T+2"},
            {"data_domain": "review", "domain_name": "点评快照",
             "latest_biz_date": date(2026, 11, 30), "etl_time": datetime(2026, 11, 30, 21, 0), "note": "月度快照，差评阈值 1–3.5 星"},
            {"data_domain": "wechat", "domain_name": "公众号",
             "latest_biz_date": date(2026, 11, 30), "etl_time": datetime(2026, 11, 30, 21, 0), "note": "月度快照，品牌维度"},
        ])
        session.execute(insert(EtlBatch), [
            {"batch_id": f"B{DATA_END.strftime('%Y%m%d')}", "data_domain": "sales", "batch_date": DATA_END,
             "row_count": len(data["sales"]), "status": "success"},
            {"batch_id": f"BD{DATA_END.strftime('%Y%m%d')}", "data_domain": "delivery", "batch_date": DATA_END,
             "row_count": len(data["delivery"]), "status": "success"},
        ])
        session.execute(insert(MetaDqResult), [
            {"batch_date": DATA_END, "rule_code": "DQ01", "rule_name": "流水 − 优惠 = 实收", "passed": True, "detail": ""},
            {"batch_date": DATA_END, "rule_code": "DQ02", "rule_name": "门店合计 = 品牌 = 集团", "passed": True, "detail": ""},
            {"batch_date": DATA_END, "rule_code": "DQ07", "rule_name": "成本覆盖率不低于阈值", "passed": False,
             "detail": "S0105 覆盖率 62%，S0401 覆盖率 45%"},
        ])

        # 角色与演示账号
        session.execute(insert(AppRole), [
            {"role_id": r.role_id, "role_name": r.role_name, "can_view_cost": r.can_view_cost,
             "can_view_member_detail": r.can_view_member_detail, "can_export_detail": r.can_export_detail}
            for r in ROLES.values()
        ])
        demo_password = hash_password("demo1234")
        accounts = [
            ("U_EXEC", "gm", "集团管理层", "exec", None, None, None),
            ("U_MKT", "marketing", "市场部", "mkt", None, None, None),
            ("U_BRAND", "brand_latina", "品牌负责人（拉蒂娜）", "brand", "LATINA", None, None),
            ("U_REGION", "region_east", "区域负责人（华东）", "region", None, "R_HD", None),
            ("U_STORE", "store_jingan", "门店店长（新六百店）", "store", None, None, "S0103"),
            ("U_FIN", "finance", "财务", "fin", None, None, None),
            ("U_ADMIN", "admin", "数据管理员", "admin", None, None, None),
        ]
        session.execute(insert(AppUser), [
            {"user_id": a[0], "username": a[1], "display_name": a[2], "password_hash": demo_password,
             "role_id": a[3], "active": True}
            for a in accounts
        ])
        session.execute(insert(AppUserScope), [
            {"user_id": a[0], "brand_id": a[4], "region_id": a[5], "store_id": a[6]}
            for a in accounts
        ])
        session.commit()
        print("完成。演示账号：gm/marketing/brand_latina/region_east/store_jingan/finance，密码 demo1234")
    finally:
        session.close()


def generate_store_rows() -> list[dict]:
    """门店维表行（含商户中心店铺ID；禁用门店 status=closed、无外卖平台）。"""
    return [
        {
            "store_id": s[0], "store_name": s[1], "brand_id": s[2], "region_id": s[3], "city": s[4],
            "open_date": date.fromisoformat(s[5]),
            "close_date": date.fromisoformat(s[6]) if s[6] else None,
            "status": "closed" if s[6] else "open",
            "delivery_enabled": bool(s[8]),
            "cost_coverage": s[9],
            "scale": s[7],
            "src_code": f"POS-{s[0]}",
            "mch_store_id": s[10],
        }
        for s in STORES_RAW
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 WD 看板演示数据")
    parser.add_argument("--reset", action="store_true", help="先清空再写入")
    args = parser.parse_args()
    seed(reset=args.reset)
