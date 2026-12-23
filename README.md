# WD 集团市场部运营数据看板

四品牌（拉蒂娜 / 乐意坊 / 烤庭 / PARRILLA）全门店的运营数据看板，前后端分离：
Vue 3 + TypeScript + Element Plus + ECharts ｜ FastAPI + SQLAlchemy + PostgreSQL。

需求与口径以 [docs/](docs/) 中的文档为准：
- `docs/WD看板_系统建设需求文档_V1.0.docx`：系统设计、库表、接口、实施计划
- `docs/reference/WD运营数据看板_单文件版.html`：早期交互原型（视觉与状态呈现基线）

---

## 一、目录结构

```
WDGROUP/
├── backend/                 # 后端服务
│   ├── app/
│   │   ├── main.py          # 应用入口（CORS、路由挂载、健康检查）
│   │   ├── core/            # 配置、鉴权、权限码、请求上下文
│   │   ├── db/              # 数据库会话与基类
│   │   ├── models/          # ORM 模型：维表 / 事实表 / 应用与元数据
│   │   ├── services/        # 指标聚合、报表编排、明细、导出、AI
│   │   └── api/             # 路由：字典、登录、业务接口
│   ├── alembic/             # 数据库迁移
│   ├── scripts/seed_demo_data.py   # 确定性演示数据
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/                # 前端工程
│   ├── src/
│   │   ├── api/             # 请求层（含角色头、统一解包）
│   │   ├── stores/          # 筛选与权限状态（Pinia）
│   │   ├── router/          # 路由（hash 模式）
│   │   ├── components/      # 通用组件：KPI、表格、图表、抽屉、AI 面板
│   │   ├── views/           # 六个页面
│   │   └── utils/           # 格式化与图表配置
│   ├── vite.config.ts       # 开发代理 /api → 后端
│   └── Dockerfile
├── docs/                    # 需求、计划与原型的归档
└── docker-compose.yml       # 一键部署（PostgreSQL + 后端 + 前端）
```

## 二、本地运行

### 1. 后端（默认 SQLite，开箱即用）

```bash
cd backend
pip install -r requirements.txt

# 生成表结构与演示数据（固定种子，可重复执行）
python -m scripts.seed_demo_data --reset

# 启动服务
python -m uvicorn app.main:app --reload --port 8000
```

- 接口文档：http://127.0.0.1:8000/docs
- 健康检查：http://127.0.0.1:8000/health

改用 PostgreSQL：复制 `backend/.env.example` 为 `backend/.env`，把
`WD_DATABASE_URL` 指向 PG，然后执行 `alembic upgrade head` 与 seed。

### 2. 前端

```bash
cd frontend
npm install
npm run dev
```

打开 http://localhost:5173 。开发服务器已配置代理，`/api` 自动转发到 8000 端口。

### 3. 一键容器化部署

```bash
docker compose up -d --build
```

前端 http://localhost:8080 ，后端 http://localhost:8000 。首次启动会自动迁移并写入演示数据。

## 三、演示账号

开发/测试环境支持两种身份方式：

1. **请求头 X-Role**：前端右上角角色下拉即调用该方式，可选
   `exec / mkt / brand / region / store / fin`，用于快速验收权限差异。
2. **账号密码**：`POST /api/v1/auth/login`，密码统一 `demo1234`。

| 账号 | 角色 | 数据范围 |
|---|---|---|
| gm | 集团管理层 | 全部门店 |
| marketing | 市场部 | 全部门店 + 重点会员明细 |
| brand_latina | 品牌负责人 | 拉蒂娜 |
| region_east | 区域负责人 | 华东 |
| store_jingan | 门店店长 | 拉蒂娜·静安店 |
| finance | 财务 | 全部门店 + 成本明细 |

生产环境请把 `WD_ENV` 设为 `prod`：此时关闭 X-Role 回退、关闭自动建表，必须走 Alembic 迁移与真实登录。

## 四、关键约定（改代码前请先读）

1. **比率不落库**：汇总额只存分子与分母，比率在查询时重算。
   集团/品牌/区域的折扣率、人均、毛利率等都遵循此规则，禁止对门店比率取平均。
2. **同比只算可比门店**：`services/aggregation.py::comparable_stores` 逐店判定
   新店、闭店、无数据并在响应中返回排除原因，页面直接展示。
3. **五类状态贯穿全链路**：不适用 / 待补 / 待财务确认 / 缺失 / 拆分不一致。
   状态由后端给出（字段或状态标记），前端只做展示，不做推断。
4. **缺失不补 0**：缺数据不进分子分母，另报覆盖率。
5. **口径唯一来源**：指标定义存 `meta_metric_def`，`/api/v1/metrics` 下发，
   前端“口径说明”直接读它，不在页面硬编码公式。
6. **权限在后端**：行级范围由 `core/deps.py` + `services/scope_service.py` 收窄；
   列级（成本、会员明细）由能力位控制，接口层对无权限字段直接返回 null。
7. **AI 只读语义层**：`services/ai_service.py` 仅调用聚合结果组装答案，
   不生成自由 SQL；越权或非白名单问题直接拒答，并写审计。

## 五、接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/filters` | 字典与权限能力位（品牌/区域/门店/平台/期间） |
| GET | `/api/v1/metrics` | 指标字典（口径说明页数据源） |
| GET | `/api/v1/overview` | 首页 KPI、趋势、品牌对比、排行、异常、更新时间 |
| GET | `/api/v1/sales` | 经营与折扣（预算完成、折扣结构、门店表） |
| GET | `/api/v1/items` | 菜品与套餐（排行、畅销滞销、调价对比） |
| GET | `/api/v1/members` | 会员（新增/活跃/复购、等级、重点账户） |
| GET | `/api/v1/delivery` | 外卖与毛利（平台对比、毛利与覆盖率趋势） |
| GET | `/api/v1/reviews` | 营销与口碑（活动效果、星级、差评主题、公众号） |
| GET | `/api/v1/details/{type}` | 明细（store_daily / discount / item_sales / member_daily / key_account / delivery_order / delivery_cost / activity / review） |
| GET | `/api/v1/exports/page` | 页面汇总导出（csv/xlsx，写审计） |
| POST | `/api/v1/ai/ask` | 自然语言问数 |
| POST | `/api/v1/ai/report` | 生成运营月报（Markdown） |

所有业务接口共用筛选参数：`period / start / end / brand / region / store / platform / category / meal`。
响应统一为 `{ code, message, data }`，`data.meta` 带期间、范围、口径版本、更新时间与能力位。

## 六、演示数据说明

`scripts/seed_demo_data.py` 用固定哈希种子生成，重复执行结果一致：

- 26 家门店，覆盖四品牌四区域，2025-01-01 至 2026-12-21 的日粒度数据；
- 刻意埋入的场景：新店不可比（拉蒂娜·解放碑）、闭店（乐意坊·望京）、
  单日缺失（乐意坊·徐汇 12-18）、优惠拆分不一致（烤庭·陆家嘴）、
  成本覆盖不足（烤庭·华强北、PARRILLA·观音桥）、结算缺失（乐意坊·虹桥 · 饿了么）、
  12 月才开通外卖（PARRILLA·观音桥）；
- 数据仅用于界面与口径验证，**不代表真实经营数据**。

## 七、当前进度与后续

已完成（P1 可运行版本）：数据模型、迁移、种子数据、指标聚合与六个页面、明细、导出审计、AI 问数、角色权限。

下一步按需求文档第十四章推进：
- P2：接入真实营业与外卖数据源，替换 seed；
- P3：商品分类生效日期与调价版本管理接入后台主数据；
- P4：导出审批流与 SSO 登录；
- P5：AI 接入内网模型网关，补充问数评测集。

待业务/财务确认的口径问题见需求文档第十七章（Q1–Q12），未确认前相关指标统一带“待财务确认”标注。
