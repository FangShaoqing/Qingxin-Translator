"""
Qingxin Translator - Database
数据库初始化与管理
"""

from peewee import SqliteDatabase, Model
from pathlib import Path

from app.constants import DATABASE_FILE

# 数据库实例
db = SqliteDatabase(None)


class BaseModel(Model):
    """基础模型类"""
    class Meta:
        database = db


def init_db(db_path: Path = None) -> None:
    """
    初始化数据库
    
    Args:
        db_path: 数据库文件路径，默认使用 DATABASE_FILE
    """
    if db_path is None:
        db_path = DATABASE_FILE
    
    # 确保数据目录存在
    db_path.parent.mkdir(parents=True, exist_ok=True)
    
    # 初始化数据库连接
    db.init(str(db_path))
    db.connect()
    
    # 导入模型以确保表被创建
    from models.history import History
    from models.favorite import Favorite, FavoriteGroup
    from models.billing import UsageRecord

    # 创建表
    db.create_tables([History, Favorite, FavoriteGroup, UsageRecord], safe=True)
    _ensure_indexes(db)

    print(f"Database initialized: {db_path}")


_INDEX_STATEMENTS = (
    "CREATE INDEX IF NOT EXISTS idx_history_created_at ON history(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_history_source_text ON history(source_text)",
    "CREATE INDEX IF NOT EXISTS idx_favorite_source_text ON favorite(source_text)",
    "CREATE INDEX IF NOT EXISTS idx_usage_record_created_at ON usage_record(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_usage_record_model ON usage_record(model)",
)


def _ensure_indexes(database) -> None:
    """为已有/新建数据库幂等补齐常用查询索引。"""
    for statement in _INDEX_STATEMENTS:
        try:
            database.execute_sql(statement)
        except Exception:
            pass


def close_db() -> None:
    """关闭数据库连接"""
    if not db.is_closed():
        db.close()
        print("Database connection closed")


def get_db() -> SqliteDatabase:
    """获取数据库实例"""
    return db
