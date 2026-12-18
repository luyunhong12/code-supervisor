# 动态依赖和业务契约

这两项检查需要 `--run-commands`，每个场景使用独立源码副本，报告记录本次唯一标识、规范哈希和实际结果。它们验证已声明场景，不能证明任意输入下的全部业务正确性。运行的是项目代码，隔离副本不是安全沙箱。

## 动态依赖

```toml
checks = ["runtime-dependencies", "business-contracts"]
[settings.runtime-dependencies]
inputs = ["src", "package.json"]
architecture = "architecture.json"
runner = "node"
[settings.runtime-dependencies.scenarios]
normal = ["src/main.mjs", "normal"]
```

Node 24 的同步模块解析钩子记录实际 import/require/createRequire，包括计算型路径，并交给现有模块分类、分层和外部依赖白名单规则。选定源码必须全部出现在场景联合观察结果中；这不代表所有分支已覆盖。内置收集器限当前进程；发现 child_process/worker_threads 会拒绝声称完整通过。浏览器、Worker 或其他运行时需使用 `runner="report"` 接口并实现相应采集器，不能使用静态图冒充运行时证据。

外部 runner 的 scenarios 命令支持 `{workspace}`、`{report}`、`{scenario}`、`{run_id}`。输出 JSON 必须恰好包含 `version:1, scenario, run_id, modules, edges, unsupported:[]`。modules 是工程内规范 POSIX 文件路径，edges 每项为 `{source,target,external}`；内部目标必须在 modules 中，外部目标使用 npm 包名或 `node:` 内置名称。重复、缺失、旧报告、错误退出和未支持执行环境均拒绝通过。采集器及项目代码属于受信任输入，此协议不是对恶意程序的防伪机制。

## 业务契约

```toml
[settings.business-contracts]
inputs = ["src", "tests", "package.json"]
contract = "business.json"
argv = ["node", "tests/business.mjs", "{request}", "{report}"]
```

契约 JSON 为 `{version:1,cases:[...]}`；每个 case 必须包含唯一 id、中文 description、input 与非空 assertions。断言包含 `path`（JSON Pointer）、`operator`、`expected`，支持 eq/min/max/type。eq 比较严格 JSON 值，不把 true、1、1.0 混同；min/max 仅比较数值；type 支持 null/boolean/string/integer/number/array/object。工具禁止执行任意表达式。

每次命令读取 `{request}`：`{version:1,case,run_id,input}`，真实调用业务代码后写入 `{report}`：`{version:1,case,run_id,observations}`。工具自行读取 observations 并执行断言，不接受项目自报的通过分数。缺失业务字段产生失败诊断；报告结构、身份或契约不合法产生错误。规范在运行中改变也会拒绝通过。

`architecture` 与 `contract` 文件自动加入报告 policy 哈希；运行程序、其他输入文件和引用配置应纳入 source/policy，便于报告对比。示例见 `examples/contracts-demo`。建议业务负责人维护真实的正常、边界、拒绝及错误场景；未声明业务需求不会自动推断出来。

### 跨模块输出一致性

同一场景下，运行器可以在 observations 中同时记录上游请求和下游接收结果。以下条件核对两端的任务编号，配合 transitions 检查任务状态轨迹。

```json
{"path":"/dispatch/taskId","operator":"same_as","expected":"/replay/taskId"}
```

两条 JSON Pointer 必须不同。任一字段缺失或 JSON 类型、值不同都无法通过。两个字段都允许为空时，相同的 null 会通过相等比较。编号必须存在且为整数时，还应对编号使用 type 条件。关联哪个业务实体、允许哪些状态转换由项目定义。

### 按编号核对批量记录

若上游派发和下游回放的任务顺序可能不同，可使用以下条件。

```json
{"path":"/replay/tasks","operator":"same_records","expected":{"path":"/dispatch/tasks","key":"taskId","fields":["state","quantity"]}}
```

两端都应提供非空记录数组。每条记录的 taskId 必须是整数或非空字符串，且在各自数组内唯一。工具先确认两端任务编号集合相同，再逐项比较 state 和 quantity 的 JSON 类型和值。缺失、重复或多出的编号以及缺少比较字段都会导致失败。该条件只核对声明的字段。若顺序属于业务约束，请另行使用 same_as 核对有序数组。
