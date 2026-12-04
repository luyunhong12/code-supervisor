# 2026-12-05 质量补强说明

本轮不降低变异分数门槛，也不排除存活变异。补充报告信任边界、配置验证、CLI、例外管理、报告比较、真实 TypeScript/jscpd/dependency-cruiser 协议测试。前端示例增加错误消息及 Vue 原生事件与组件事件隔离测试，变异最低分数提高到 100。

等价代码处理：移除固定 ASCII 配置输出中无效果的 ensure_ascii 参数，以及重复检测报告不必要的绝对路径选项；C++ 默认初始化兼容逻辑以 AST 形状匹配表达，保留必要的类型、父节点和初始化器约束。目录链接保留 Windows 必需的目录标志并测试其跨平台协议。

Python 依赖升级到 Black 26.10.1、pytest 9.0.3，并锁定新增依赖 pytokens 0.4.1。升级后重新格式化明确的源码文件、运行回归测试和依赖审计。

前端 c8 升至 12.0.0；使用有版本范围的 npm overrides 修复 minimatch、glob、qs，避免将旧版 minimatch 的函数 API 强制替换成不兼容接口。初始化安装器生成相同覆盖规则，保留项目已有配置，遇到冲突明确报错。C++ 辅助工具锁文件同时更新 cross-spawn。

最终通过情况及对应证据以根目录 VALIDATION.md 为准；本文只说明修复范围。

C++ 空值保护存活项的复核依据：[Tree-sitter C++ v0.23.4 节点定义](https://raw.githubusercontent.com/tree-sitter/tree-sitter-cpp/v0.23.4/src/node-types.json)。已匹配的 `optional_parameter_declaration.type` 和 `compound_literal_expression.value` 均为 required 字段；删除不可能触发的联合空值保护，保留实际类型及初始化器约束，并增加残缺构造函数回归测试。
