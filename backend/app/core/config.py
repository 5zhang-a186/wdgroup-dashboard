"""应用配置。

所有配置项均可通过环境变量覆盖，便于本地、测试、生产使用同一份代码。
配置前缀统一为 WD_，例如 WD_DATABASE_URL。
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局配置。"""

    model_config = SettingsConfigDict(env_prefix="WD_", env_file=".env", extra="ignore")

    # 应用信息
    app_name: str = "WD 集团市场部运营数据看板"
    api_prefix: str = "/api/v1"
    env: str = "dev"

    # 数据库：默认 SQLite 便于本地直接运行；生产改为 PostgreSQL
    # 例：postgresql+psycopg2://wd:wd@localhost:5432/wd_dashboard
    database_url: str = "sqlite:///./data/wd_dashboard.db"
    database_echo: bool = False

    # 鉴权
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 480

    # 跨域（前端开发服务器）
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # 业务常量
    # data_cutoff 是“所有相对期间（本月/上月/近30天）的锚点”，不是系统当天：
    # 演示数据只到 2026-12-21，若用系统当天会算出空区间，正式环境改由 meta_data_freshness 驱动。
    data_cutoff: str = "2026-12-21"
    # 点评与公众号为月度快照，最新一期所在月份单独配置，不随日粒度 cutoff 变化。
    snapshot_month: str = "2026-11"
    ratio_digits: int = 1             # 比率展示小数位
    export_row_limit: int = 200000    # 单次导出硬上限
    # 审批阈值必须小于 export_row_limit，否则“超上限报错”会先于“要求审批”触发，审批流程形同虚设。
    export_approval_threshold: int = 100000  # 超过该行数需审批


@lru_cache
def get_settings() -> Settings:
    """单例配置，避免重复解析环境变量。"""
    return Settings()


settings = get_settings()
