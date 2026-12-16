# 代码督导队 - 架构设计文档

## 当前检查入口

新项目可使用 `supervisor check /项目路径 --auto --deep` 生成检查草稿。详见[首次检查](../README.md#新项目首次检查)和[检查边界](capabilities.md)。

Java 的公共导入路径是 `code_supervisor.java`。包内的 `project.py` 负责 Maven 模块和编译版本识别，`evidence.py` 读取 XML 报告。JavaAudit.java 和 SpringIndex.java 随包发布。接入步骤见 [Java 指南](java.md)。

下文保留早期设计背景，当前仓库执行的架构规则见[架构约束](architecture.md)。

## 总体设计

Code Supervisor 是一个多工具集成的代码质量检查框架。其核心设计目标是：

1. **统一的质量契约** - 跨多种编程语言和工具的一致性检查
2. **灵活的工具适配** - 支持多种检查工具的无缝集成
3. **精细的诊断证据** - 每个问题都有可追踪的位置和指纹
4. **增量检查能力** - 支持报告对比和修复验证

---

## 架构分层

### 1. CLI 层 (`cli.py`)

**职责**: 命令行界面和工作流编排

```text
┌─────────────────────────────────────┐
│ CLI Commands                        │
│ ├─ init      (项目初始化)          │
│ ├─ check     (执行检查)             │
│ ├─ compare   (报告对比)             │
│ ├─ doctor    (环境诊断)             │
│ └─ install   (依赖安装)             │
└─────────────────────────────────────┘
            ↓
     工作流协调层
     ├─ 加载配置
     ├─ 选择检查器
     ├─ 执行任务
     └─ 生成报告
```

**关键函数**:

- `main()` - 命令分发器
- `outcome()` - 确定退出码

### 2. 配置管理层 (`config.py`)

**职责**: 加载、验证和管理项目配置

```text
supervisor.toml (用户配置)
        ↓
   config.load()
        ↓
   ┌─────────────────────┐
   │ 配置对象            │
   ├─ version           │
   ├─ checks[]          │
   ├─ options{}         │
   ├─ exceptions        │ → exceptions.json
   └─ policy_hashes{}   │
        ↓
  validate_settings()
        ↓
   检查选项合法性
```

**验证规则**:

- 百分比选项: 0-100 之间的有限数字
- 文件路径: 必须存在且在工程内
- 选项范围: 按工具类型验证

### 3. 任务执行层 (`tasks.py`)

**职责**: 通用的任务定义和执行模式

```python
class Task:
    def execute(root, files, options, output) → Result

Result = {
    "id": str,              # 检查名称
    "status": "pass|fail|error|not-run",
    "findings": [           # 诊断列表
        {
            "file": str,
            "line": int,    # 1-indexed
            "rule": str,
            "message": str,
            "fingerprint": str  # SHA256
        }
    ]
}
```

**执行模式**:

1. 验证输入（文件范围、选项合法性）
2. 准备工具环境（生成配置、安装依赖）
3. 执行工具（subprocess）
4. 解析输出（适配器层）
5. 验证结果（边界检查）

### 4. 工具适配层

#### 4.1 前端质量检查 (`frontend_quality.py`)

```text
工具选择
├─ js-complexity     → Plato
├─ js-duplicates     → jscpd
├─ js-coverage       → NYC/Vitest
├─ js-audit          → npm audit
├─ js-types          → TypeScript/tsc
├─ js-dependencies   → madge
└─ js-mutation       → Stryker

每个工具:
  Input: (root, files, options, output)
         ↓
  Execute: 运行工具获得原始报告
         ↓
  Parse: 转换为通用 Result 格式
         ↓
  Validate: 检查输出完整性
         ↓
  Output: Result 对象
```

**关键方法**:

- `complexity()` - 代码复杂度
- `duplicates()` - 重复代码检测
- `coverage()` - 测试覆盖率
- `vulnerabilities()` - 安全审计
- `types()` - 类型检查
- `dependencies()` - 依赖分析
- `mutation()` - 变异测试

**边界验证规则**:

- 重复代码: 百分比在 [0, 100]
- 覆盖率: 整数计数有效范围
- 变异分数: 完整分母计算
- 配置错误: 必须有可定位位置

#### 4.2 前端文档检查 (`frontend.py`)

```text
工具选择
├─ frontend-lint     → ESLint
├─ frontend-docs     → ESLint + 文档插件
└─ frontend-quality  → 合并上述结果

协议转换:
  ESLint JSON
         ↓
  验证规则存在性
         ↓
  统一消息格式
         ↓
  Result 对象
```

**关键方法**:

- `eslint()` - 代码规则检查
- `frontend_docs()` - 文档和参数检查

#### 4.3 参数文档检查 (`parameter_docs.py`)

```text
仅参数模式 (parameters_only=True)
         ↓
  跳过文件/组件检查
         ↓
  仅检查函数参数文档
         ↓
  降低误报率
```

#### 4.4 架构检查 (`architecture.py`)

```text
架构策略 (architecture.json)
  ├─ layers[]      (层级定义)
  ├─ modules[]     (模块分类)
  └─ rules         (依赖规则)
         ↓
  依赖图分析 (madge)
         ↓
  规则验证
  ├─ 层间依赖合法性
  ├─ 外部依赖声明
  └─ 循环依赖检测
         ↓
  Result 对象
```

#### 4.5 异常管理 (`exceptions.py`)

```text
异常登记 (exceptions.json)
  {
    "id": "EX-1",
    "check": "eslint",
    "fingerprint": "sha256(...)",
    "owner": "team",
    "reason": "migration",
    "expires": "2027-01-01"
  }
         ↓
  指纹匹配 (SHA256)
         ↓
  时效性检查
         ↓
  门禁放行
```

**关键方法**:

- `fingerprint()` - 生成问题指纹
- `apply_exceptions()` - 应用异常规则
- `validate_exceptions()` - 验证异常文件完整性

### 5. 报告生成层 (`reporting.py`)

**职责**: 收集结果、生成报告、比对分析

```text
任务结果[]
         ↓
┌─ 聚合 ─────────────┐
│ ├─ 通过/失败统计  │
│ ├─ 政策哈希记录  │
│ ├─ 源码快照信息  │
│ └─ 配置选项存档  │
└────────────────────┘
         ↓
Report = {
  "root": str,
  "files": {filename: language},
  "results": Task结果数组,
  "config_sha256": str,
  "policy_hashes": {policy_file: hash},
  "source_unchanged": bool,
  "exit_code": 0|1|2
}
         ↓
┌─────────────────────────────┐
│ 报告对比 (compare_reports) │
├─ 政策变化检测               │
├─ 源码变化检测               │
├─ 新增诊断识别               │
├─ 验证状态判定               │
└─────────────────────────────┘
```

**对比逻辑**:

```python
def compare_reports(before, after):
    检查 policy_hashes 存在性
         ↓
    检查 source_unchanged
         ↓
    逐项目比较诊断集合
         ↓
    return {
        "policy_unknown": bool,    # 缺策略证据
        "unverified": bool,        # 无法确认修复
        "resolved": bool,          # 修复已确认
        "new_findings": [],        # 新诊断
        "removed_findings": []     # 移除诊断
    }
```

---

## 数据流示例

### 场景: 执行 ESLint 检查

```text
1. 用户执行: supervisor check .
   │
   ├─ config.load() → 读取 supervisor.toml
   │  ├─ 验证 checks=["frontend-docs"]
   │  └─ 加载选项 (files, eslint_config 等)
   │
   ├─ frontend.frontend_docs()
   │  ├─ 生成 ESLint 配置清单
   │  │  (eslint-plugin-vue, rules={...})
   │  │
   │  ├─ execute(["eslint", ...]) → subprocess
   │  │  输出: a.js b.js 的诊断列表 (JSON)
   │  │
   │  ├─ parse_eslint_output()
   │  │  转换 → Result {
   │  │    "id": "frontend-docs",
   │  │    "status": "fail",
   │  │    "findings": [
   │  │      {
   │  │        "file": "a.js",
   │  │        "line": 42,
   │  │        "rule": "jsdoc/require-description",
   │  │        "message": "缺少函数说明",
   │  │        "fingerprint": "sha256(...)"
   │  │      }
   │  │    ]
   │  │  }
   │  │
   │  └─ validate_result()
   │     检查所有诊断都在声明范围内
   │
   ├─ exceptions.apply_exceptions()
   │  如果 EX-42 指纹匹配，改为 gate_status=pass
   │
   ├─ reporting.generate_report()
   │  生成 report.json 和 report.txt
   │
   └─ return exit_code = 0|1|2

2. 用户稍后运行修复

3. 用户执行: supervisor compare before.json after.json
   │
   ├─ compare_reports()
   │  对比诊断集合
   │  │
   │  ├─ 验证两个报告都有 policy_hashes
   │  ├─ 验证两个报告 config_sha256 一致
   │  ├─ 验证 source_unchanged = true
   │  │
   │  └─ return {
   │      "unverified": false,
   │      "resolved": true,  # 诊断已移除
   │      "new_findings": [], # 未引入新问题
   │    }
   │
   └─ return exit_code = 0 (成功验证)
```

---

## 关键设计决策

### 1. 为什么用指纹而不是行号？

```text
问题: 代码行号不稳定
  - 添加注释 → 行号变化
  - 格式化 → 行号变化
  - 合并冲突 → 行号大幅变化

解决: 使用 SHA256 指纹
  - fingerprint = SHA256(["rule", "file", "message"])
  - 即使行号变，指纹保持不变
  - 支持精确异常匹配
```

### 2. 为什么需要源码快照？

```text
问题: 确保报告的可验证性
  - before 报告中的诊断可能在 after 中消失
  - 是修复了？还是改了代码（新问题替代旧问题）？

解决: 记录 source_unchanged 标志
  - 源码未变 + 诊断减少 → 修复确认 ✅
  - 源码已变 + 诊断减少 → 未知（新旧问题混合）❌
  - 源码未变 + 诊断增加 → 引入新问题 ❌
```

### 3. 为什么政策哈希很重要？

```text
问题: 检查配置变化
  - 改了 ESLint 规则 → 诊断会变
  - 改了覆盖率目标 → 通过/失败状态变
  - 用户可能用不同的策略重新检查

解决: 记录政策文件的哈希
  - 检查时存储 architecture.json, exceptions.json 的哈希
  - 对比时验证哈希一致
  - 不一致 → 拒绝对比（防止混淆不同策略下的结果）
```

---

## 扩展点

### 添加新的检查工具

1. **在 `tasks.py` 中定义任务类**

   ```python
   def your_tool(root, files, options, output) -> Result:
       # 1. 验证输入
       # 2. 生成配置
       # 3. 执行工具
       # 4. 解析输出
       # 5. 验证结果
       return Result(...)
   ```

2. **在 `config.py` 中添加验证规则**

   ```python
   # 验证工具特定选项
   if check == "your-tool":
       validate_your_tool_options(options)
   ```

3. **在 `cli.py` 中注册**

   ```python
   TASKS = {
       "your-tool": your_tool,
       ...
   }
   ```

---

## 测试策略

### 分层测试

```text
单元测试 (小文件)
├─ 工具适配层 (test_*.py)
│  ├─ 边界验证
│  ├─ 协议转换
│  └─ 错误处理
│
├─ 配置管理 (test_config_*.py)
│  ├─ 参数验证
│  └─ 文件查找
│
└─ 报告生成 (test_reporting*.py)
   ├─ 对比逻辑
   └─ 政策验证

集成测试 (大文件)
├─ CLI 工作流 (test_cli*.py)
├─ 完整检查流程 (test_integration*.py)
└─ 实际文件处理 (test_*_integration.py)
```

### 契约测试

每个工具都有严格的"协议契约"：

```python
# test_frontend_quality_contracts.py
# 验证: 重复代码报告必须有:
# - 百分比在 [0, 100]
# - 完整文件列表
# - 指纹正确性
# - 行号有效性
```

---

## 性能考虑

### 当前优化

1. **避免重复读取文件**

   ```python
   # ❌ 坏的做法
   lines = file.read_text().split('\n')  # I/O 1
   byte_size = len(file.read_bytes())    # I/O 2

   # ✅ 好的做法
   content = file.read_bytes()           # I/O 1
   lines = content.decode().split('\n')
   byte_size = len(content)
   ```

2. **工具并行执行**
   - 多个检查器可独立运行
   - 支持 `--parallel` 选项（未来）

### 未来优化方向

1. **增量检查**
   - 仅检查 git diff 中的文件
   - 节省 50-70% 的检查时间

2. **缓存机制**
   - 缓存不变文件的检查结果
   - 仅重新检查修改的文件

3. **分布式检查**
   - 支持 CI/CD 中的分布式执行
   - 多个工作节点并行检查

---

## 故障排除指南

### 常见问题

**Q: 为什么同一个文件的诊断有时 appear 有时不 appear？**

A: 检查以下:

1. 源码是否真的改变了 (`source_unchanged` 标志)
2. 检查配置是否改变了 (验证 `policy_hashes`)
3. 是否应用了异常 (`exceptions.json`)

**Q: 为什么 source_unchanged=true 但诊断数量不同？**

A: 这是错误状态，应该拒绝。检查:

1. 是否正确的检查生成了报告
2. 是否修改了检查选项 (`configured_options`)
3. 工具版本是否升级 (可能引入新规则)

**Q: 为什么 compare 返回 exit_code=2？**

A: 表示无法确认修复状态。原因包括:

1. 缺少一侧的 `policy_hashes`
2. `source_unchanged` 为 false
3. 检查配置不一致

---

## 相关文件导航

| 文件 | 职责 |
|------|------|
| `src/code_supervisor/cli.py` | 命令行接口 |
| `src/code_supervisor/config.py` | 配置管理 |
| `src/code_supervisor/tasks.py` | 任务定义 |
| `src/code_supervisor/frontend_quality.py` | 前端质量工具 |
| `src/code_supervisor/frontend.py` | 前端文档工具 |
| `src/code_supervisor/architecture.py` | 架构检查 |
| `src/code_supervisor/exceptions.py` | 异常管理 |
| `src/code_supervisor/reporting.py` | 报告生成 |
| `tests/test_remediation_contracts.py` | 核心契约测试 |
| `docs/test-organization.md` | 测试文件说明 |
