"""检查结果缓存机制 - 加速增量检查。"""

import hashlib
import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

import tomli


class CheckCache:
    """检查结果缓存。

    支持:
    - 按文件内容哈希缓存结果
    - 按工具配置版本验证缓存
    - 自动过期检查
    """

    def __init__(self, cache_dir: Path | None = None):
        """初始化缓存。

        Args:
            cache_dir: 缓存目录，默认为 .generated/supervisor/.cache
        """
        self.cache_dir = cache_dir or Path(".generated/supervisor/.cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_file = self.cache_dir / "metadata.json"
        self._metadata = self._load_metadata()

    def _load_metadata(self) -> dict:
        """加载缓存元数据。"""
        if self.metadata_file.exists():
            try:
                data = json.loads(self.metadata_file.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return {}
                return {
                    key: entry
                    for key, entry in data.items()
                    if isinstance(entry, dict)
                    and Path(key).name == key
                    and key != "metadata"
                }
            except (ValueError, OSError):
                return {}
        # 初始化元数据文件
        self.metadata_file.write_text("{}", encoding="utf-8")
        return {}

    def _save_metadata(self) -> None:
        """保存缓存元数据。"""
        self.metadata_file.write_text(
            json.dumps(self._metadata, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    def file_hash(self, file_path: Path) -> str:
        """计算文件内容哈希。

        Args:
            file_path: 文件路径。

        Returns:
            SHA256 哈希（十六进制）。
        """
        content = file_path.read_bytes()
        return hashlib.sha256(content).hexdigest()

    def config_hash(self, config_path: Path) -> str:
        """计算配置文件哈希。

        Args:
            config_path: 配置文件路径（TOML）。

        Returns:
            配置的 SHA256 哈希。
        """
        content = config_path.read_text(encoding="utf-8")
        return hashlib.sha256(content.encode()).hexdigest()

    def get_cache_key(self, check_id: str, file_path: Path, config_hash: str) -> str:
        """生成缓存键。

        Args:
            check_id: 检查器 ID（如 "eslint"）
            file_path: 源文件路径
            config_hash: 配置哈希

        Returns:
            缓存键
        """
        file_hash = self.file_hash(file_path)
        key_parts = [check_id, str(file_path), file_hash, config_hash]
        key_string = "|".join(key_parts)
        return hashlib.sha256(key_string.encode()).hexdigest()[:16]

    def get(self, cache_key: str) -> dict[str, Any] | None:
        """从缓存获取结果。

        Args:
            cache_key: 缓存键

        Returns:
            缓存的结果，或 None 如果不存在/过期
        """
        entry = self._metadata.get(cache_key)
        if not entry:
            return None

        entry_ttl = entry.get("ttl_hours")
        if self._is_expired(entry.get("timestamp"), entry_ttl):
            self._metadata.pop(cache_key, None)
            self._save_metadata()
            return None

        cache_file = self.cache_dir / f"{cache_key}.json"
        if not cache_file.exists():
            self._metadata.pop(cache_key, None)
            self._save_metadata()
            return None

        try:
            if cache_file.is_symlink():
                return None
            data = cache_file.read_bytes()
            if hashlib.sha256(data).hexdigest() != entry.get("sha256"):
                return None
            result = json.loads(data)
            if not isinstance(result, dict) or result.get("status", "pass") not in (
                "pass",
                "fail",
            ):
                return None
            return result
        except (ValueError, OSError):
            return None

    def set(self, cache_key: str, result: dict[str, Any], ttl_hours: int = 24) -> None:
        """保存结果到缓存。

        Args:
            cache_key: 缓存键
            result: 检查结果
            ttl_hours: 缓存生存时间（小时）
        """
        cache_file = self.cache_dir / f"{cache_key}.json"

        if result.get("status", "pass") not in ("pass", "fail"):
            self.invalidate(cache_key)
            return
        data = json.dumps(
            result, indent=2, ensure_ascii=False, allow_nan=False
        ).encode()
        cache_file.write_bytes(data)

        # 更新元数据
        self._metadata[cache_key] = {
            "timestamp": datetime.now().isoformat(),
            "ttl_hours": ttl_hours,
            "size_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        self._save_metadata()

    def invalidate(self, cache_key: str) -> None:
        """使缓存失效。

        Args:
            cache_key: 缓存键
        """
        cache_file = self.cache_dir / f"{cache_key}.json"
        cache_file.unlink(missing_ok=True)
        self._metadata.pop(cache_key, None)
        self._save_metadata()

    def clear_expired(self, force_hours: int = 48) -> int:
        """清理过期缓存。

        Args:
            force_hours: 强制清理超过此小时数的缓存

        Returns:
            清理的缓存条数
        """
        expired_keys = [
            key
            for key, entry in self._metadata.items()
            if self._is_expired(entry.get("timestamp"), force_hours)
            or self._is_expired(entry.get("timestamp"), entry.get("ttl_hours"))
        ]

        for key in expired_keys:
            self.invalidate(key)

        return len(expired_keys)

    def clear_all(self) -> None:
        """清理所有缓存。"""
        for cache_file in self.cache_dir.glob("*.json"):
            if cache_file != self.metadata_file:
                cache_file.unlink()

        self._metadata.clear()
        self._save_metadata()

    def stats(self) -> dict[str, Any]:
        """获取缓存统计信息。

        Returns:
            包含缓存统计的字典
        """
        total_size = 0
        for key in self._metadata:
            cache_file = self.cache_dir / f"{key}.json"
            if cache_file.exists():
                try:
                    total_size += cache_file.stat().st_size
                except OSError:
                    pass

        return {
            "total_entries": len(self._metadata),
            "total_size_mb": round(total_size / 1024 / 1024, 2),
            "cache_dir": str(self.cache_dir),
            "entries": self._metadata,
        }

    @staticmethod
    def _is_expired(timestamp_str: str | None, hours: int = 24) -> bool:
        """检查缓存是否过期。

        Args:
            timestamp_str: 时间戳字符串（ISO 格式）
            hours: 过期时间（小时）

        Returns:
            是否过期
        """
        if (
            not timestamp_str
            or type(hours) not in {int, float}
            or not math.isfinite(hours)
            or hours <= 0
        ):
            return True

        try:
            timestamp = datetime.fromisoformat(timestamp_str)
            age_hours = (datetime.now() - timestamp).total_seconds() / 3600
            return age_hours < 0 or age_hours > hours
        except (ValueError, TypeError):
            return True


class CacheConfig:
    """缓存配置。"""

    def __init__(self, config_path: Path):
        """从配置文件读取缓存设置。

        Args:
            config_path: supervisor.toml 路径
        """
        self.config_path = config_path
        self.enabled = True
        self.ttl_hours = 24
        self.max_size_mb = 500
        self._load_config()

    def _load_config(self) -> None:
        """从 supervisor.toml 加载缓存配置。"""
        if not self.config_path.exists():
            return

        try:
            with open(self.config_path, "rb") as f:
                config = tomli.load(f)

            cache_config = config.get("cache", {})
            self.enabled = cache_config.get("enabled", True)
            self.ttl_hours = cache_config.get("ttl_hours", 24)
            self.max_size_mb = cache_config.get("max_size_mb", 500)
        except (tomli.TOMLDecodeError, OSError):
            pass

    def should_use_cache(self) -> bool:
        """是否应使用缓存。

        Returns:
            是否启用缓存
        """
        return self.enabled
