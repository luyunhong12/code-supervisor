# 当前验证状态：0.4.0

## 2026 年 12 月 16 日 Java 模块拆分后回归

- 提交 1fb6b0d 的暂存快照 full 检查退出码为 0，1,521 项测试通过。从源码包构建 wheel 后，在干净环境运行了 Java 检查。
- 原有四个示例通过 35 项检查。java-demo 和 twin-demo 使用 deep，spring-demo 使用 full，分别通过 5、5、3 项检查。Maven 使用离线缓存，未验证在线 OSV 查询。
- 本轮未启动 24 小时测试，未执行全仓库 deep 或远端 CI 验收。

## 2026 年 12 月 16 日第 51 至 55 轮专项验证

- 驱动副本的 8 个实现文件有 23 条 Clang-Tidy 诊断，需逐条确认。TSan 在默认布局下运行失败，仅在隔离测试进程固定地址布局后完成对照和驱动测试。
- C++ 示例扩展变异中 1 个被检出，1 个存活。ROS 2 工作空间 7 份接口与原样快照一致，生命周期转换使用测试轨迹验证。
- 22 轮本机仿真约 421 秒，837 个进程组样本，RSS 峰值 240.02 MiB，首尾增加 48.84 MiB，线程峰值 51，文件描述符峰值 194。实验上限分别为 1024 MiB、128 和 1024，首尾和分窗增长上限分别为 160 MiB、64 和 512。进程重复启停和共享页会影响 RSS，仍需持续运行同一进程并按实际负载复测。
- 故障日志统计与资源采样独立分析。另用本机管道验证同一次运行内的资源和三次超时恢复联合判定，未连接现场设备。

## 2026 年 12 月 15 日第 50 轮复核

`supervisor capabilities --json` 列出 46 项注册检查。原文的 15 个方向、已有证据和未完成工作见[开发进度](docs/development-progress.md)。本次没有发布新版本。

| 验证对象 | 本地结果 | 仍需确认 |
| --- | --- | --- |
| 工具和示例 | doctor --verify 列出 27 项可用记录，4 个示例共通过 35 项检查 | 本机环境不代表干净主机或远端 CI |
| 原始项目副本 | deep 执行 18 项，17 项通过，参数说明检查报告 2 条诊断 | 22 个范围外文件、22 条人工复核记录和 29 个候选能力 |
| ROS 2 本机验收 | 两个进程、5 条消息按序到达，双订阅并发验证通过 | 生产消息、跨主机通信和现场负载 |
| C++ 覆盖率 | 复核 8 个驱动实现文件的 gcovr 数据，生成 447 组补测建议 | 未命中分支 977 个，尚未据此补测业务代码 |
| 内存检测 | 从头构建接口包和驱动包，仅驱动包启用 ASan 与 UBSan，两个 CTest 入口通过 | 全工作区插桩仍受运行库加载顺序影响 |
| 线程检测 | 原始日志可区分内存映射冲突和静态 TLS 空间不足 | 未获得可判定业务竞争的 TSan 结果 |

原始配置的 deep 没有启用上述全部专项检查。覆盖率、内存、线程和跨进程验收各自使用独立证据。仓库自身的完整变异测试、长时间生产负载和实机验收仍未完成。

## 2026 年 12 月 15 日第 35 轮复核

第 34 轮暂存快照通过 full 和 mypy，1383 项测试通过。重新运行 `bash scripts/verify-examples.sh`，4 个示例通过，共 35 项检查，选中 14 个文件。详见[分项进度](docs/development-progress.md)。

仓库自身的 deep 在修复隔离环境的解析器缓存路径后通过了当时的 1369 项基线测试。限时 420 秒的运行记录了 9 个被测试识别的变异，随后超时退出（124）。没有完整变异分数。示例验证和本地提交检查不能替代 GitHub 上的 deep 和发布检查。

### ROS 2 项目副本

| 验证对象 | 结果 | 范围 |
| --- | --- | --- |
| 原始输入 | deep 完成 18 项，17 项通过，退出码 1 | 一个 YAML 容器键和一个标量键缺少逐键说明 |
| 两行注释修订 | quick 通过 5 项，加载工作区后 deep 通过 18 项 | 仅修改独立副本，保留原检查配置 |
| 本机模拟 | 两个 CTest 入口通过 | 不含现场设备 |
| ASan 和 UBSan | 10 项核心用例通过 | 不覆盖整个 ROS 进程组 |

从空工作区首次运行时，构建成功，后续命令找不到新生成的接口库、Python 模块和 CMake 包，退出码 2。复现时先在独立副本加载 ROS 2 Jazzy，执行项目配置的 colcon 构建命令，在启动检查的同一终端执行 `source install/local_setup.bash`，再运行 deep。构建子进程不会更新父进程的环境。

原配置将 `src` 中的 22 个文件纳入检查。另外 22 个可识别源码文件位于 `external`，需单独核对。报告还列出 29 个未配置的候选能力，需按项目适用性筛选。完成全部已配置检查不能证明项目没有风险。

## 2026 年 12 月 15 日早期验证

本轮规则集 2026.12.10。第十三轮暂存快照的 full 和 mypy 通过，1242 个测试全部执行，0 跳过。四个独立示例的 deep 检查均返回 0，Python 9 项、C++ 9 项、契约 4 项、前端 9 项，共 31 项通过。各示例的输入快照一致。复现方法与其余验收范围见[工程检查说明](docs/project-review.md)和[分项进度](docs/development-progress.md)。

本地已完成 Twine 严格检查、源码包重建和干净环境安装。已核验两个 wheel 和一个源码包的 SHA-256 清单。没有发布新版本。

本地未执行仓库自身完整的 deep 变异测试。GitHub 上仍在执行或排队的检查、真实 ROS 系统测试和 PLC 实机验收均不计入本轮通过项。以下历史数据仅适用于当时的规则集。

## 历史验证

更新日期：2026-12-05（Asia/Shanghai）；规则集 2026.12.3。本轮 TypeScript 注释、TOML/INI 参数说明、动态依赖和业务契约检查已接入，正式目录的本地验证全部通过。

### 验证结果

| 检查 | 结果 |
| --- | --- |
| 完整回归 | 955 项通过，比 0.3.1 增加 158 项；正式目录再次通过 |
| 全部核心 Python 变异候选 | 1308 / 1308 检出；最终存活、未覆盖、执行错误、无效、预算耗尽均为 0 |
| 自身文档、逐参数说明、Black、Ruff | 通过 |
| 前端示例 deep | 文档、复杂度、重复、类型、依赖边界、覆盖率、依赖审计和变异全部通过 |
| 前端示例覆盖率 | 行、分支、函数、语句均为 100% |
| 前端示例变异 | 17 / 17 检出，分数与最低门槛均为 100% |
| Python / C++ 示例 deep | 两类完整检查通过，正式目录再次通过 |
| 新契约示例 deep | TypeScript、TOML/INI 注释、真实动态加载边界及四个库存业务用例通过 |
| Python 依赖 | 完整锁文件审计 0 已知漏洞；pip check 通过 |
| npm 依赖 | 根工具链、前端示例、C++ 辅助工具三份锁文件审计均为 0 已知漏洞 |
| 全新前端环境 | 仅安装 frontend 依赖，CI 等价清单 467 项测试通过 |
| 发布验证 | wheel/sdist 构建、twine 严格检查、从源码包重建、源码树外干净安装、Python/JS/TypeScript/TOML 实际规则及失败退出码验证通过 |
| 正式同步 | 同步前核对无并发修改，保留原文件备份；正式复验后全部扫描源码哈希与最终验证快照一致 |

### 变异复核方式

原有 22 个核心 Python 模块和维护脚本全部保留，另纳入 structured_docs.py、runtime_contracts.py，共 24 个目标。没有降低门槛、排除核心模块或添加例外。

完整 1308 个候选先分为四个互不重叠的集合，每组执行全部 950 项测试与独立覆盖率基线；结果为 1307 个检出、1 个存活。存活项揭示 Vue 初始化模板缺少真实 TypeScript 解析回归。

随后仅追加 5 项 Vue 回归测试，并修复 TypeScript 前端检查器对本地别名、继承和循环引用的完整性判定。初始化、前端注释、参数文档三个受影响 Python 适配器的全部 203 个候选，使用完整 955 项测试重新执行，全部检出。所有 Python 生产源码、规范、工具链和候选集合保持一致；汇总明确核对唯一前端实现变更及测试追加差异，替换对应模块的复核记录，其余候选保留完整执行证据。正式目录再次执行全部 955 项回归。

[汇总脚本](.generated/expansion-0.4.0/aggregate-verification.py)核对完整候选 ID 集合、重复项、结果、源码哈希、规范及工具链一致性。中断和探索轮次不计入最终通过结果；首次完整运行的存活记录保留，不改写历史证据。

Shell 安装／发布流程经语法及实际执行验证；前端 .mjs 检查器经真实前端测试验证。Python 变异数量不表示这些非 Python 文件也执行了同一种变异分析。

### 本次功能与边界

- [TypeScript 与配置注释](docs/typescript-standard.md)：支持 TS/TSX、Vue TypeScript、本地类型别名和继承；不能展开的外部成员和循环引用明确失败。原生类型不要求重复写 JSDoc 类型。
- [动态依赖与业务契约](docs/runtime-contracts.md)：Node 内置采集实际 import/require/createRequire 解析边，复用模块分类及层边界规则；其他执行环境通过完整报告接口接入。业务条件由工具根据实际输出计算。
- 动态检查只覆盖已执行场景；内置 Node 收集器不声称覆盖浏览器、子进程或 Worker。业务契约必须由项目明确填写，不自动推断未声明需求，也不证明全部业务正确。
- 修复项目外报告目录的类型依赖和 Stryker 依赖解析；核心 CI 显式传递隔离测试所需的前端依赖目录，新契约示例接入前端 CI 并归档报告。

### 证据

- [完整候选最终汇总](.generated/expansion-0.4.0/summary.json)与[最终候选记录](.generated/expansion-0.4.0/mutator.json)。
- [首次完整深度检查](.generated/expansion-0.4.0/initial-deep/summary.json)、[复核报告归档](.generated/expansion-0.4.0/vue-followup/)、[原始路径映射](.generated/expansion-0.4.0/archived-reports.json)。
- [正式目录检查结果清单](.generated/expansion-0.4.0/formal-results.json)、[完整回归](.generated/expansion-0.4.0/full.log)、[前端 deep](.generated/expansion-0.4.0/frontend-deep.log)、[新契约示例](.generated/expansion-0.4.0/contracts-deep.log)。
- [Python deep](.generated/expansion-0.4.0/python-deep.log)、[C++ deep](.generated/expansion-0.4.0/cpp-deep.log)、[全新前端测试](.generated/expansion-0.4.0/fresh-frontend.log)。
- [Python 审计](.generated/expansion-0.4.0/python-audit.log)、[npm 根](.generated/expansion-0.4.0/npm-root.log)、[npm 示例](.generated/expansion-0.4.0/npm-demo.log)、[npm 辅助工具](.generated/expansion-0.4.0/npm-tools.log)。
- [正式发布验证](.generated/expansion-0.4.0/release.log)；产物及 SHA256SUMS 位于 `.generated/release/0.4.0/`，未上传包注册表。

本页记录本地已完成验证。远端 CI 的独立状态以相应提交的 GitHub Actions 记录为准，不将本地结果冒充远端运行结果。
