from functools import lru_cache
from urllib.parse import urlsplit

from pymongo import MongoClient
from pymongo.database import Database

from ..config import get_settings


def is_local_mongodb_uri(uri: str) -> bool:
    parsed = urlsplit(uri)
    if parsed.scheme != "mongodb" or not parsed.netloc:
        return False
    authority = parsed.netloc.rsplit("@", 1)[-1]
    return (
        "," not in authority
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    )


@lru_cache(maxsize=1)
def get_mongo_client() -> MongoClient:
    settings = get_settings()
    if not is_local_mongodb_uri(settings.mongodb_uri):
        raise ValueError("Only a local MongoDB server is allowed.")
    return MongoClient(
        settings.mongodb_uri,
        serverSelectionTimeoutMS=settings.mongodb_server_selection_timeout_ms,
    )


def get_database() -> Database:
    return get_mongo_client()[get_settings().mongodb_database]


def ping_database() -> None:
    get_database().command("ping")


def close_mongo_client() -> None:
    if get_mongo_client.cache_info().currsize:
        get_mongo_client().close()
        get_mongo_client.cache_clear()
