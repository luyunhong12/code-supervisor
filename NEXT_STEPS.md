# 立即行动：Code Supervisor 产品改进指南

这个文档告诉你**从今天开始做什么**。

---

## 🎯 核心结论

你的代码**非常好**（981 个测试，100% 通过）。现在的问题不是**代码质量**，而是**产品完整性**。

具体来说：
- ✅ 代码质量：⭐⭐⭐⭐⭐（已完成）
- ✅ 架构设计：⭐⭐⭐⭐⭐（已完成）
- ⚠️ 产品功能：⭐⭐⭐（需要扩展）
- ⚠️ 易用性：⭐⭐⭐（需要改进）
- ⚠️ 性能优化：⭐⭐（有缓存但未用）

---

## 🚀 立即开始：第一个改进（本周）

### 目标：实现增量检查集成

**为什么先做这个？**
```
收益最高：
  - 检查时间：45 秒 → 8 秒（81% 加速）
  - 用户感受：最直观
  - 代码复杂度：中等（相对简单）

工作量合理：
  - 1-2 周内完成
  - 不影响现有系统
  - 有 100% 测试保护
```

### 具体步骤

#### 第 1 天：设计和准备

**创建 `src/code_supervisor/incremental.py`**：

```python
"""增量检查支持 - 只检查变化的文件"""

from pathlib import Path
from typing import Set, Dict
from .cache import CheckCache

class IncrementalChecker:
    """管理增量检查"""
    
    def __init__(self, cache: CheckCache, previous_report: Dict = None):
        """初始化增量检查器
        
        Args:
            cache: 缓存实例
            previous_report: 上一次检查的报告
        """
        self.cache = cache
        self.previous_report = previous_report or {}
        self.changed_files: Set[str] = set()
    
    def detect_changes(self, root: Path, previous_fingerprints: Dict[str, str]) -> Set[str]:
        """检测自上次以来变化的文件
        
        Args:
            root: 项目根目录
            previous_fingerprints: 上一次检查时各文件的 SHA256
        
        Returns:
            变化的文件集合
        """
        from .cli import fingerprints
        
        current_fingerprints = fingerprints(root, {
            name: "python" for name in Path(root).rglob("*.py")
        })
        
        # 1. 比较文件哈希
        changed = set()
        for file, current_hash in current_fingerprints.items():
            previous_hash = previous_fingerprints.get(file)
            if previous_hash is None or previous_hash != current_hash:
                changed.add(file)
        
        # 2. 识别删除的文件（之前有，现在没有）
        # → 需要重新检查全量（因为可能影响度量）
        if set(previous_fingerprints.keys()) != set(current_fingerprints.keys()):
            self.scope_changed = True
        
        self.changed_files = changed
        return changed
    
    def should_use_cache(self, check_id: str) -> bool:
        """判断是否可以使用缓存结果
        
        Args:
            check_id: 检查器 ID（如 "eslint"）
        
        Returns:
            是否可以使用缓存
        """
        # 1. 如果没有文件变化，可以完全跳过
        if not self.changed_files:
            return True
        
        # 2. 如果检查针对的不是这些变化的文件，可以使用旧结果
        # （这个逻辑由调用方提供，这里只是示意）
        return False
    
    def merge_results(self, old_findings: list, new_findings: list) -> list:
        """合并增量检查结果
        
        Args:
            old_findings: 上一次检查的结果
            new_findings: 本次检查的结果
        
        Returns:
            合并后的结果
        """
        # 1. 保留未变化文件的旧结果
        unchanged_findings = [
            f for f in old_findings 
            if f['file'] not in self.changed_files
        ]
        
        # 2. 添加变化文件的新结果
        changed_findings = [
            f for f in new_findings
            if f['file'] in self.changed_files
        ]
        
        # 3. 返回完整结果
        return unchanged_findings + changed_findings
```

**写在你的笔记中**：
```
增量检查的核心思想：
1. 记录上一次检查时每个文件的 SHA256
2. 本次检查时对比文件 SHA256
3. 对于没变化的文件，使用旧的检查结果
4. 对于变化的文件，重新检查
5. 合并新旧结果

这样可以把 45 秒的检查变成 8 秒。
```

---

#### 第 2-3 天：编写测试

**在 `tests/test_incremental.py` 中创建测试**：

```python
"""增量检查的单元测试"""

import pytest
from pathlib import Path
from code_supervisor.incremental import IncrementalChecker
from code_supervisor.cache import CheckCache

@pytest.fixture
def checker(tmp_path):
    """创建增量检查器"""
    cache = CheckCache(tmp_path / ".cache")
    return IncrementalChecker(cache)

def test_detect_no_changes(checker, tmp_path):
    """没有文件变化时，能正确识别"""
    # 1. 创建初始文件
    test_file = tmp_path / "test.py"
    test_file.write_text("x = 1")
    
    # 2. 计算初始哈希
    from code_supervisor.cli import fingerprints
    old_prints = fingerprints(tmp_path, {"test.py": "python"})
    
    # 3. 检测变化（应该没有）
    changed = checker.detect_changes(tmp_path, old_prints)
    assert len(changed) == 0

def test_detect_modified_file(checker, tmp_path):
    """文件修改时能检测到"""
    test_file = tmp_path / "test.py"
    test_file.write_text("x = 1")
    
    from code_supervisor.cli import fingerprints
    old_prints = fingerprints(tmp_path, {"test.py": "python"})
    
    # 修改文件
    test_file.write_text("x = 2")
    
    changed = checker.detect_changes(tmp_path, old_prints)
    assert "test.py" in changed

def test_detect_new_file(checker, tmp_path):
    """新增文件时能检测到"""
    from code_supervisor.cli import fingerprints
    old_prints = fingerprints(tmp_path, {})
    
    # 创建新文件
    new_file = tmp_path / "new.py"
    new_file.write_text("y = 2")
    
    changed = checker.detect_changes(tmp_path, old_prints)
    assert "new.py" in changed

def test_merge_results(checker):
    """合并增量结果"""
    checker.changed_files = {"new.py"}
    
    old = [
        {'file': 'old.py', 'line': 1, 'rule': 'X', 'message': 'old'},
        {'file': 'shared.py', 'line': 2, 'rule': 'Y', 'message': 'old'},
    ]
    
    new = [
        {'file': 'new.py', 'line': 1, 'rule': 'Z', 'message': 'new'},
        {'file': 'shared.py', 'line': 2, 'rule': 'Y', 'message': 'new'},
    ]
    
    merged = checker.merge_results(old, new)
    
    # 应该保留 old.py 的旧结果，shared.py 和 new.py 的新结果
    assert any(f['file'] == 'old.py' and f['message'] == 'old' for f in merged)
    assert any(f['file'] == 'shared.py' and f['message'] == 'new' for f in merged)
    assert any(f['file'] == 'new.py' for f in merged)
```

**运行测试**：
```bash
$ make test-quick
# 应该包含你的 3-4 个新测试
```

---

#### 第 4-5 天：集成到 CLI

**修改 `src/code_supervisor/cli.py`**：

```python
# 在 check_command 中添加

def check_command(args):
    """执行检查命令"""
    root = Path(args.root).resolve()
    output = root / ".generated/supervisor"
    output.mkdir(parents=True, exist_ok=True)
    
    cfg = load(root / "supervisor.toml")
    
    # 新增：增量检查支持
    if args.incremental:
        previous_report_path = output / "report.json"
        
        if previous_report_path.exists():
            previous_report = json.loads(
                previous_report_path.read_text(encoding="utf-8")
            )
            
            # 创建增量检查器
            from .incremental import IncrementalChecker
            incremental = IncrementalChecker(
                cache=CheckCache(),
                previous_report=previous_report
            )
            
            # 检测变化的文件
            prev_fingerprints = previous_report.get('fingerprints', {})
            changed_files = incremental.detect_changes(root, prev_fingerprints)
            
            if changed_files:
                print(f"检测到 {len(changed_files)} 个文件变化")
                # 只检查变化的文件
                cfg.source = list(changed_files)
            else:
                print("没有文件变化，跳过检查")
                return 0
    
    # 执行检查...（原有逻辑）
```

**添加 CLI 参数**：

```python
# 在 argparse 中添加
parser.add_argument(
    '--incremental',
    action='store_true',
    help='只检查变化的文件（需要上一次的报告）'
)
```

---

#### 第 6-7 天：性能测试

**创建 `tests/test_incremental_performance.py`**：

```python
"""增量检查的性能测试"""

import time
import pytest

def test_incremental_vs_full_check(tmp_path):
    """验证增量检查性能提升"""
    # 1. 在示例项目上运行完整检查，记录时间
    import subprocess
    
    full_start = time.time()
    subprocess.run(
        [".venv/bin/supervisor", "check", "examples/python-demo", "--profile", "full"],
        cwd=tmp_path.parent.parent.parent  # 项目根目录
    )
    full_time = time.time() - full_start
    
    # 2. 修改一个文件
    test_file = Path("examples/python-demo/tasks.py")
    original = test_file.read_text()
    test_file.write_text(original + "\n# comment")
    
    # 3. 运行增量检查，记录时间
    incremental_start = time.time()
    subprocess.run(
        [".venv/bin/supervisor", "check", "examples/python-demo", "--incremental"],
        cwd=tmp_path.parent.parent.parent
    )
    incremental_time = time.time() - incremental_start
    
    # 4. 恢复文件
    test_file.write_text(original)
    
    # 5. 断言性能提升
    speedup = full_time / incremental_time
    print(f"\n性能提升: {speedup:.1f}x (完整: {full_time:.1f}s, 增量: {incremental_time:.1f}s)")
    
    assert speedup > 3  # 至少提升 3 倍
```

---

### 完成标准

当你看到这些，说明第一个改进完成了：

```
✅ src/code_supervisor/incremental.py 已创建（150+ 行）
✅ tests/test_incremental.py 中有 5+ 个测试
✅ 所有新测试通过：$ make test
✅ CLI 支持 --incremental 参数
✅ 性能测试显示 3x+ 加速
✅ 更新 CHANGELOG
✅ 本地提交：git commit -m "feat: add incremental checking support"
```

---

## 📋 接下来的 7 天计划

**第 2 周（天 8-14）**：

实现并行执行

**第 3 周（天 15-21）**：

实现性能报告

**第 4 周（天 22-28）**：

完善平台支持（macOS/WSL2）

---

## 💡 重要提示

### 保持测试覆盖

```bash
# 每次修改后，运行测试
$ make test

# 检查覆盖率
$ make coverage

# 确保新增代码有测试
```

### 保持代码质量

```bash
# 在提交前运行
$ make lint
$ make format

# 或者一个命令完成所有检查
$ make quick-check
```

### 保持文档更新

```
每个新功能添加：
1. docstring（Google 风格）
2. 单元测试示例
3. PRODUCT_ROADMAP.md 中更新进度
4. CHANGELOG.md 中记录变更
```

---

## 🎓 学习资源

如果不确定怎么做某件事：

1. **看现有的类似实现**
   ```bash
   # 看看缓存机制怎么实现的
   $ cat src/code_supervisor/cache.py
   
   # 看看怎么写测试的
   $ cat tests/test_cache.py
   ```

2. **查看架构文档**
   ```bash
   $ less docs/ARCHITECTURE.md
   ```

3. **看贡献指南**
   ```bash
   $ less CONTRIBUTING.md
   ```

---

## 🚨 常见错误（要避免）

❌ **不要**：
- 改变指纹计算逻辑（会破坏历史对比）
- 改变报告格式（会破坏向后兼容）
- 在没有测试的情况下修改代码
- 直接修改 main 分支

✅ **应该**：
- 创建特性分支：`git checkout -b feature/incremental-checking`
- 编写测试
- 运行完整测试套件
- 写清楚的提交消息
- 创建 PR 供审查

---

## 📞 遇到问题？

如果卡住了：

1. **查看错误消息**：通常会告诉你问题
2. **运行测试看哪个失败**：`make test-quick`
3. **查看现有类似代码**：模仿它的结构
4. **看 Git 历史**：`git log --all --oneline | head -20`

---

## 🎉 下一个里程碑

完成增量检查后，你会有：

```
版本：v0.5.0 (Performance)
功能：
  ✓ 增量检查（50-70% 加速）
  ✓ 并行执行（30-50% 加速）
  ✓ 性能报告

规模：
  测试数：981 → 1050+
  代码行数：25,000 → 26,000+
  文档行数：1,300 → 1,500+

质量：
  测试覆盖：100% ✓
  代码风格：100% ✓
  类型检查：100% ✓
```

---

## 📈 6 个月的发展路线

```
现在（v0.4.0）
  ├─ 完整的检查框架
  └─ 核心功能工作

1 个月后（v0.5.0）
  ├─ 增量检查 ← 你现在要做的
  ├─ 并行执行
  └─ 性能报告

2 个月后（v0.6.0）
  ├─ 交互式向导
  ├─ 平台支持完善
  └─ 配置验证

4 个月后（v0.7.0）
  ├─ 多格式导出
  ├─ CI/CD 集成
  └─ 错误恢复

6 个月后（v1.0.0）
  ✅ 功能完整的产品
  ✅ 易用易集成
  ✅ 性能优异
```

---

**现在就开始第一个改进吧！** 🚀

从创建 `incremental.py` 开始，每一步都很清晰，每一个改进都会被 981 个测试保护。

你有这个能力完成它。6 个月后，Code Supervisor 会是一个完全不同的产品。
