# 引擎启动时从环境变量读取数据库、Redis 和 Java 控制面的连接配置。
# 读 Settings.load 可以看到默认连到哪里，以及配置填错时哪些检查会让启动立即停止。
import os
import re
from dataclasses import dataclass
from sqlalchemy.engine import URL


@dataclass(frozen=True)
class Settings:
    database: object
    redis_url: str
    prefix: str
    control: str
    token: str
    queue_size: int

    @classmethod
    def load(cls):
        # 分开传入用户名、密码和库名，让驱动处理密码里的特殊字符。
        url = URL.create(
            "mysql+aiomysql",
            username=os.environ["GW_DB_USER"],
            password=os.environ["GW_DB_PASSWORD"],
            host=os.getenv("GW_DB_HOST", "127.0.0.1"),
            port=int(os.getenv("GW_DB_PORT", "3307")),
            database=os.getenv("GW_DB_NAME", "ai_gateway_platform"),
        )
        # 只接受约定的业务库和测试库，避免配置失误时读写别的项目。
        if not re.fullmatch(r"ai_gateway_platform(?:_test(?:_[0-9a-f]{12})?)?", url.database):
            raise ValueError("Unexpected gateway database")
        token = os.environ["GW_INTERNAL_TOKEN"]
        if len(token) < 32:
            raise ValueError("GW_INTERNAL_TOKEN must contain at least 32 characters")
        return cls(
            url,
            os.getenv("GW_REDIS_URL", "redis://127.0.0.1:6380/0"),
            os.getenv("GW_REDIS_PREFIX", "aigw:"),
            os.getenv("GW_CONTROL_URL", "http://127.0.0.1:8080"),
            token,
            int(os.getenv("GW_LOG_QUEUE_SIZE", "1000")),
        )
