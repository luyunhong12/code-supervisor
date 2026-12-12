# 贡献指南

感谢你对代码督导队的兴趣！本指南说明如何参与项目开发和维护。

## 开发环境设置

### 1. 克隆仓库

```bash
git clone https://github.com/luyunhong12/code-supervisor.git
cd code-supervisor
```

### 2. 创建虚拟环境

```bash
python3.12 -m venv .venv
source .venv/bin/activate  # Linux/macOS
# 或
.venv\Scripts\activate     # Windows
```

### 3. 安装开发依赖

```bash
# 安装项目及开发工具
pip install -e ".[dev]"

# 安装 pre-commit hooks（自动格式检查）
.venv/bin/python -m pre_commit install
```

### 4. 验证安装

```bash
# 运行完整测试套件
make test

# 检查代码格式
make lint

# 生成覆盖率报告
make coverage
```

---

## 工作流程

### 1. 创建特性分支

```bash
# 从最新的 main 创建分支
git checkout -b feature/your-feature-name
```

分支命名约定:

- `feature/` - 新功能
- `fix/` - 漏洞修复
- `docs/` - 文档更新
- `perf/` - 性能优化
- `refactor/` - 代码重构
- `test/` - 测试添加

### 2. 开发和测试

```bash
# 修改代码后，运行测试
make test

# 或针对特定文件
pytest tests/test_your_feature.py -v

# 检查代码风格
make lint
```

**测试要求**:

- ✅ 所有新代码必须有对应测试
- ✅ 测试覆盖率不能下降
- ✅ 所有测试必须通过
- ✅ 不能忽略或跳过测试

### 3. 提交更改

```bash
# 添加修改的文件
git add src/ tests/ docs/

# 提交（pre-commit hooks 会自动检查）
git commit -m "type: description

Detailed explanation if needed.

Fixes #123"
```

提交消息格式:

```text
type(scope): description

[optional body]

[optional footer]
```

类型包括:

- `feat` - 新功能
- `fix` - 漏洞修复
- `refactor` - 代码重构（无功能变化）
- `perf` - 性能优化
- `docs` - 文档更新
- `test` - 测试添加/修改
- `chore` - 维护任务（依赖升级等）
- `style` - 格式调整（无逻辑变化）

示例:

```text
feat(frontend): add mutation testing support

- Integrate Stryker with vitest runner
- Support incremental mutation analysis
- Generate mutation score metrics

Fixes #456
```

### 4. 推送并创建 Pull Request

```bash
git push -u origin feature/your-feature-name
```

然后在 GitHub 上创建 Pull Request (PR)。

**PR 检查清单**:

- [ ] 分支名称清晰
- [ ] 标题描述修改内容
- [ ] 描述部分说明"为什么"和"如何"
- [ ] 包含相关 Issue 链接
- [ ] 测试全部通过
- [ ] 文档已更新
- [ ] 代码风格符合要求

PR 模板:

```markdown
## 描述
简要说明这个 PR 做了什么。

## 类型
- [ ] 新功能
- [ ] 漏洞修复
- [ ] 文档更新
- [ ] 性能优化

## 相关 Issue
Fixes #123

## 测试
- [ ] 添加了新测试
- [ ] 所有测试通过
- [ ] 覆盖率未下降

## 检查清单
- [ ] 代码遵循风格指南
- [ ] 文档已更新
- [ ] 没有引入新的 warnings
- [ ] commit 消息清晰
```

---

## 代码风格指南

### Python 代码

#### 格式化

使用 Black（自动格式化）:

```bash
black src/ tests/
```

配置见 `pyproject.toml`:

- 行长: 88 字符
- 目标 Python: 3.11+

#### 命名约定

```python
# 模块名: 小写 + 下划线
frontend_quality.py

# 类名: PascalCase
class CheckError:
    pass

# 函数/方法名: snake_case
def parse_eslint_output():
    pass

# 常量: UPPER_SNAKE_CASE
MAX_TIMEOUT = 300

# 私有方法: 前缀 _
def _internal_helper():
    pass
```

#### 类型提示

```python
# ✅ 添加类型提示
def execute(
    argv: list[str],
    root: Path,
    log: Path,
    timeout: int
) -> dict[str, Any]:
    pass

# ❌ 避免
def execute(argv, root, log, timeout):
    pass
```

#### Docstring 风格

使用 Google 风格:

```python
def calculate_metrics(data: list[dict]) -> dict:
    """计算代码质量指标。

    Args:
        data: 诊断项目列表。

    Returns:
        包含指标的字典：
            - total: 总诊断数
            - by_severity: 按严重级别分类

    Raises:
        ValueError: 如果数据格式无效。
    """
```

### 测试代码

#### 测试文件组织

```python
# 1. 导入区
import pytest
from code_supervisor import module

# 2. Fixture 定义
@pytest.fixture
def sample_data(tmp_path):
    """创建测试数据。"""
    return tmp_path / "data.json"

# 3. 测试函数
@pytest.mark.parametrize("case", [...])
def test_your_feature(sample_data, case):
    """验证特定行为。"""
    # Arrange
    expected = ...

    # Act
    result = your_function()

    # Assert
    assert result == expected
```

#### 测试命名

```text
test_<function>_<scenario>_<outcome>

示例:
- test_parse_eslint_with_valid_json_returns_result
- test_parse_eslint_with_missing_rule_raises_error
- test_duplicate_at_boundary_passes
```

#### 契约测试

关键行为必须用参数化测试覆盖：

```python
@pytest.mark.parametrize(
    "percentage,expected",
    [
        (0, "pass"),        # 零值
        (5, "pass"),        # 恰好达到门槛
        (5.1, "fail"),      # 超出门槛
        (100, "fail"),      # 最大值
    ]
)
def test_duplicate_threshold(percentage, expected):
    """验证所有边界情况。"""
```

### 文档

#### Markdown 格式

````markdown
# 标题 1

## 标题 2

### 标题 3

**粗体** 和 *斜体*

- 列表项 1
- 列表项 2
  - 嵌套项

> 引用

```python
# 代码块
```

| 列 | 表 |
|----|-----|
| A  | B   |

````

#### 文档中文规范

- 中文和英文之间加空格: "代码 supervisor 实现"
- 中文和数字之间加空格: "968 个测试"
- 链接使用相对路径: `[文档](docs/ARCHITECTURE.md)`

---

## 修复漏洞

### 1. 报告漏洞

如果发现安全问题，**不要** 在 Issue 中公开。

请通过以下方式私下报告:

- Email: [维护者邮箱] (待补充)
- GitHub Security Advisory

### 2. 修复流程

```text
Issue 分类 → 分配优先级 → 创建分支 → 修复 → 测试 → PR → 审查 → 合并
```

---

## 添加新功能

### 1. 设计讨论

大功能需要先讨论:

```markdown
# 功能提案: 增量检查

## 问题
当前检查整个项目，耗时长。

## 建议解决方案
- 记录上次检查结果
- 仅检查 git diff 中的文件
- 节省 50-70% 时间

## 实现方案
1. 添加 `--incremental` 标志
2. 存储检查快照
3. 比对并过滤输入

## 预期工作量
- 实现: 8 小时
- 测试: 4 小时
```

### 2. 实现

见上面的"工作流程"部分。

### 3. 文档更新

新功能必须更新文档:

- 在 `docs/` 中添加或更新相关文档
- 在 `README.md` 中更新功能列表
- 在 `CHANGELOG.md` 中记录更新

---

## 测试覆盖率要求

| 模块 | 最低覆盖率 |
|------|----------|
| 核心任务 | 95% |
| 工具适配器 | 90% |
| 配置管理 | 90% |
| 报告生成 | 85% |
| CLI | 80% |

运行覆盖率报告:

```bash
make coverage

# 或
pytest --cov=src/code_supervisor --cov-report=html tests/
# 在 htmlcov/index.html 查看详细信息
```

---

## 便利命令

创建 `Makefile` 用于常见任务:

```bash
make test          # 运行所有测试
make test-quick    # 快速测试 (仅必要的)
make lint          # 检查代码风格
make format        # 自动格式化代码
make coverage      # 生成覆盖率报告
make docs          # 生成文档 (HTML)
make clean         # 清理临时文件
make install-dev   # 安装开发依赖
make pre-commit    # 安装 pre-commit hooks
```

---

## 审查流程

PR 需要至少 1 个维护者的批准。

### 审查关注点

```text
代码质量
├─ 是否有单元测试？
├─ 测试覆盖率是否足够？
├─ 代码是否遵循风格指南？
└─ 是否有边界情况测试？

设计
├─ 解决方案是否合理？
├─ 是否与现有代码一致？
├─ 是否考虑了性能？
└─ 是否有向后兼容性问题？

文档
├─ 是否有 docstring？
├─ 用户文档是否更新？
├─ 是否有相关 Issue 链接？
└─ 是否更新了 CHANGELOG？
```

---

## 发布流程

版本号遵循 Semantic Versioning (MAJOR.MINOR.PATCH)。

### 发布步骤

1. 更新 `CHANGELOG.md`
2. 更新 `pyproject.toml` 中的版本
3. 创建 Git tag: `git tag v0.1.0`
4. 推送 tag: `git push origin v0.1.0`
5. 创建 GitHub Release (自动触发 CI 发布)

---

## 获取帮助

### 文档和资源

- 📖 [架构设计](docs/ARCHITECTURE.md) - 系统设计详解
- 📋 [测试组织](docs/test-organization.md) - 测试文件说明
- 📝 [改进计划](IMPROVEMENTS.md) - 已知的改进方向

### 联系方式

- **Issue** - 报告漏洞或建议功能
- **Discussions** - 提问和讨论
- **Email** - (维护者信息待补充)

---

## 行为准则

本项目遵守 [Contributor Covenant](https://www.contributor-covenant.org/)。

简而言之:

- ✅ 尊重所有参与者
- ✅ 包容和友善
- ✅ 接受建设性批评
- ✅ 专注于项目最佳利益

✋ 不允许的行为:

- ❌ 骚扰、欺凌、仇恨
- ❌ 歧视
- ❌ 性骚扰
- ❌ 任何其他不尊重的行为

违反准则的行为将被举报并处理。

---

## 致谢

感谢所有为项目做出贡献的人！ 🎉


## 提交前的强制检查

先运行 `bash scripts/bootstrap.sh` 安装完整检查依赖，再运行
`make install-dev` 安装固定版本的开发工具和 Git 钩子。
每个新克隆都需要安装钩子；仅存在配置文件不会自动启用。

普通 `git commit` 会执行 `supervisor-staged`：从 Git 索引生成隔离副本，
按暂存的 `supervisor.toml` 运行 `full --run-commands`，随后运行 mypy。
Black、Ruff 和文档规则统一由 supervisor 执行，包含配置范围中的测试文件。
检查只读取暂存版本，不混入未暂存修改、未跟踪源码；不自动暂存或提交修复。
修改后必须重新 `git add`。失败、工具缺失、版本不一致和索引变化均阻止提交。

报告保存在 `.generated/commit-gate/`，其中 `index.json` 记录被检查的 tree。
副本复用本机工具环境和已安装的 Node 依赖，因此依赖需预先安装；它不是恶意代码沙箱。
当前不支持子模块或指向副本外部的源码符号链接，遇到时拒绝放行。
已有的文件卫生及 Markdown 检查也会运行。耗时较高的 `deep` 变异测试保留在 CI。

CI 使用相同的固定工具版本，运行提交门禁，并额外执行 deep、示例和发布检查。
覆盖率通过 `coverage run -m pytest` 收集，不依赖自动加载 pytest 插件。
管理员应在 GitHub 分支规则中将实际运行的必要 CI 检查设为合并前必须通过，
并保护规则和工作流的变更。仓库文件无法自动启用远端分支保护。
本地钩子可被 `--no-verify` 或 `SKIP` 绕过，因此不能代替远端合并保护。
