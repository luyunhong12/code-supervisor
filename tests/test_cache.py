"""缓存机制的单元测试。"""

from datetime import datetime, timedelta

import pytest

from code_supervisor.cache import CheckCache, CacheConfig


@pytest.fixture
def cache(tmp_path):
    """创建测试缓存实例。

    Args:
        tmp_path: 临时目录

    Returns:
        CheckCache 实例
    """
    return CheckCache(tmp_path / ".cache")


def test_cache_initialization(cache):
    """缓存可正确初始化。

    Args:
        cache: 缓存实例
    """
    assert cache.cache_dir.exists()
    assert cache.metadata_file.exists()
    assert cache._metadata == {}


def test_file_hash_calculation(tmp_path, cache):
    """文件哈希计算一致性。

    Args:
        tmp_path: 临时目录
        cache: 缓存实例
    """
    file = tmp_path / "test.js"
    file.write_text("export const a = 1;")

    hash1 = cache.file_hash(file)
    hash2 = cache.file_hash(file)

    # 相同内容 → 相同哈希
    assert hash1 == hash2
    assert len(hash1) == 64  # SHA256

    # 修改内容 → 不同哈希
    file.write_text("export const b = 2;")
    hash3 = cache.file_hash(file)
    assert hash3 != hash1


def test_cache_key_generation(tmp_path, cache):
    """缓存键生成的唯一性和一致性。

    Args:
        tmp_path: 临时目录
        cache: 缓存实例
    """
    file = tmp_path / "test.js"
    file.write_text("code")

    key1 = cache.get_cache_key("eslint", file, "config-v1")
    key2 = cache.get_cache_key("eslint", file, "config-v1")

    # 相同参数 → 相同键
    assert key1 == key2

    # 不同配置 → 不同键
    key3 = cache.get_cache_key("eslint", file, "config-v2")
    assert key3 != key1

    # 不同工具 → 不同键
    key4 = cache.get_cache_key("prettier", file, "config-v1")
    assert key4 != key1


def test_cache_set_and_get(cache):
    """缓存存取操作。

    Args:
        cache: 缓存实例
    """
    result = {
        "id": "eslint",
        "status": "fail",
        "findings": [{"file": "a.js", "line": 1, "rule": "x"}],
    }

    cache.set("key-123", result)

    # 获取缓存
    cached = cache.get("key-123")
    assert cached == result

    # 验证元数据
    assert "key-123" in cache._metadata
    assert cache._metadata["key-123"]["ttl_hours"] == 24


def test_cache_miss_returns_none(cache):
    """缺失的缓存返回 None。

    Args:
        cache: 缓存实例
    """
    assert cache.get("nonexistent") is None


def test_cache_invalidation(cache):
    """缓存失效操作。

    Args:
        cache: 缓存实例
    """
    result = {"status": "pass"}
    cache.set("key-456", result)

    # 验证缓存存在
    assert cache.get("key-456") is not None

    # 失效缓存
    cache.invalidate("key-456")

    # 验证缓存已移除
    assert cache.get("key-456") is None
    assert "key-456" not in cache._metadata


def test_cache_expiry(cache):
    """缓存过期检查。

    Args:
        cache: 缓存实例
    """
    result = {"status": "pass"}
    cache.set("key-789", result, ttl_hours=1)

    # 未过期时能获取
    assert cache.get("key-789") is not None

    # 人为修改时间戳为过期
    old_time = (datetime.now() - timedelta(hours=2)).isoformat()
    cache._metadata["key-789"]["timestamp"] = old_time
    cache._save_metadata()

    # 过期后返回 None
    assert cache.get("key-789") is None


def test_clear_expired_caches(cache):
    """清理过期缓存。

    Args:
        cache: 缓存实例
    """
    # 添加新缓存
    cache.set("fresh", {"status": "pass"}, ttl_hours=24)

    # 添加过期缓存
    cache.set("stale", {"status": "pass"}, ttl_hours=1)
    old_time = (datetime.now() - timedelta(hours=48)).isoformat()
    cache._metadata["stale"]["timestamp"] = old_time
    cache._save_metadata()

    # 清理（强制清理超过 24 小时的）
    cleaned = cache.clear_expired(force_hours=24)

    assert cleaned == 1
    assert cache.get("fresh") is not None
    assert cache.get("stale") is None


def test_cache_clear_all(cache):
    """清理所有缓存。

    Args:
        cache: 缓存实例
    """
    cache.set("key-1", {"status": "pass"})
    cache.set("key-2", {"status": "fail"})

    assert len(cache._metadata) == 2

    cache.clear_all()

    assert len(cache._metadata) == 0
    assert cache.get("key-1") is None
    assert cache.get("key-2") is None


def test_cache_stats(cache):
    """缓存统计信息。

    Args:
        cache: 缓存实例
    """
    cache.set("stat-1", {"status": "pass", "findings": []})
    cache.set("stat-2", {"status": "fail", "findings": [{"file": "a.js"}]})

    stats = cache.stats()

    assert stats["total_entries"] == 2
    assert stats["total_size_mb"] >= 0  # 可能非常小，所以用 >= 而不是 >
    assert "stat-1" in stats["entries"]
    assert "stat-2" in stats["entries"]


def test_cache_config_loading(tmp_path):
    """缓存配置从 TOML 加载。

    Args:
        tmp_path: 临时目录
    """
    config_path = tmp_path / "supervisor.toml"
    config_path.write_text("""
[cache]
enabled = true
ttl_hours = 48
max_size_mb = 1000
""")

    cfg = CacheConfig(config_path)

    assert cfg.enabled is True
    assert cfg.ttl_hours == 48
    assert cfg.max_size_mb == 1000


def test_cache_config_defaults(tmp_path):
    """缺失配置使用默认值。

    Args:
        tmp_path: 临时目录
    """
    config_path = tmp_path / "supervisor.toml"
    config_path.write_text("version = 1\n")

    cfg = CacheConfig(config_path)

    assert cfg.enabled is True
    assert cfg.ttl_hours == 24
    assert cfg.max_size_mb == 500


def test_cache_persistence(tmp_path):
    """缓存数据持久化。

    Args:
        tmp_path: 临时目录
    """
    cache_dir = tmp_path / ".cache"

    # 创建缓存并存储数据
    cache1 = CheckCache(cache_dir)
    cache1.set("persist-key", {"status": "pass"})

    # 创建新实例，应加载已保存的缓存
    cache2 = CheckCache(cache_dir)
    cached = cache2.get("persist-key")

    assert cached == {"status": "pass"}


@pytest.mark.parametrize("timestamp", [None, "", "not-a-date", 42])
def test_invalid_cache_timestamp_is_not_reused(cache, timestamp):
    """时间戳缺失或损坏的缓存不能作为有效检查证据复用。

    Args:
        cache: 缓存实例。
        timestamp: 缺失、无效字符串或错误类型的时间戳。
    """
    cache.set("invalid", {"status": "pass"})
    cache._metadata["invalid"]["timestamp"] = timestamp
    assert cache.get("invalid") is None
    assert "invalid" not in cache._metadata


def test_nested_cache_and_unicode_evidence(tmp_path):
    """递归建立缓存目录，并保留可直接阅读的中文元数据与结果。

    Args:
        tmp_path: 临时目录。
    """
    cache = CheckCache(tmp_path / "nested/deep/cache")
    cache.set("检查", {"说明": "通过"})
    assert "检查" in cache.metadata_file.read_text()
    assert "通过" in (cache.cache_dir / "检查.json").read_text()
    assert cache.get("检查") == {"说明": "通过"}


def test_cache_invalidation_and_clear_remove_files(cache):
    """删除不存在的缓存可重复执行，清空必须移除实际结果文件。

    Args:
        cache: 缓存实例。
    """
    cache.invalidate("missing")
    cache.set("present", {"status": "pass"})
    cache.clear_all()
    assert cache.metadata_file.is_file()
    assert not (cache.cache_dir / "present.json").exists()
    assert cache._metadata == {}


@pytest.mark.parametrize("size", [5242, 1048576])
def test_cache_stats_exact_megabytes(cache, size):
    """统计实际文件字节数，换算并按两位小数报告 MiB。

    Args:
        cache: 缓存实例。
        size: 结果文件的精确字节大小。
    """
    cache.set("sized", {})
    (cache.cache_dir / "sized.json").write_text('"' + "x" * (size - 2) + '"')
    assert cache.stats()["total_size_mb"] == round(size / 1048576, 2)


@pytest.mark.parametrize("age,expired", [(1800, False), (3600, False), (3601, True)])
def test_cache_expiry_boundary(monkeypatch, age, expired):
    """按小时换算缓存年龄，仅超过配置时长才过期。

    Args:
        monkeypatch: 时钟替换器。
        age: 缓存年龄，单位秒。
        expired: 是否应过期。
    """

    class Clock(datetime):
        """固定当前时间以验证精确边界。"""

        @classmethod
        def now(cls):
            """返回固定时刻。"""
            return datetime(2026, 12, 12, 12)

    monkeypatch.setattr("code_supervisor.cache.datetime", Clock)
    timestamp = (Clock.now() - timedelta(seconds=age)).isoformat()
    assert CheckCache._is_expired(timestamp, 1) is expired


def test_missing_cache_config_uses_defaults(tmp_path):
    """配置文件不存在时仍使用文档声明的默认缓存设置。

    Args:
        tmp_path: 临时目录。
    """
    config = CacheConfig(tmp_path / "missing.toml")
    assert config.should_use_cache() is True
    assert config.ttl_hours == 24 and config.max_size_mb == 500


@pytest.mark.parametrize("status", ["error", "not-run", "not-applicable", "unknown"])
def test_failed_execution_invalidates_old_pass(cache, status):
    """执行失败或未运行时旧结果也应失效。

    Args:
        cache: 临时缓存。
        status: 不具备完成证据的状态。
    """
    cache.set("check", dict(status="pass"))
    cache.set("check", dict(status=status))
    assert CheckCache(cache.cache_dir).get("check") is None


def test_modified_valid_json_is_not_reused(cache):
    """同长度的合法 JSON 被替换也不能作为原结果复用。

    Args:
        cache: 临时缓存。
    """
    cache.set("check", dict(status="fail"))
    file = cache.cache_dir / "check.json"
    file.write_text(file.read_text().replace("fail", "pass"))
    assert cache.get("check") is None


def test_cache_clock_and_ttl(cache):
    """拒绝未来时间并按短于强制清理时间的实际有效期清理。

    Args:
        cache: 临时缓存。
    """
    cache.set("future", dict(status="pass"))
    cache._metadata["future"]["timestamp"] = (
        datetime.now() + timedelta(hours=1)
    ).isoformat()
    assert cache.get("future") is None
    cache.set("old", dict(status="pass"), ttl_hours=1)
    cache._metadata["old"]["timestamp"] = (
        datetime.now() - timedelta(hours=2)
    ).isoformat()
    assert cache.clear_expired() == 1
