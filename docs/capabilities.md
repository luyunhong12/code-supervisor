# 能力与验证边界（0.4.0）

执行 `supervisor capabilities` 可查看当前安装版本的检查清单，附加 `--json` 可供脚本使用。当前共登记 59 项检查，默认模式为 quick 的有 13 项、full 有 35 项、deep 有 10 项、stability 有 1 项。项目自定义命令另计。实际适用范围、启用状态和执行结果见每次检查的 `report.json`。

`command_gate` 表示是否需要 `--run-commands`。required 需要，none 无需，conditional 在 `command_conditions` 所列条件下需要。条件包括指定编译数据库、自定义可执行程序或参数文档涉及 JavaScript。`language` 为空表示没有统一的单语言筛选，仍需核对具体工具的输入。settings 列出可识别的设置字段，各字段还需满足类型和组合约束。

[Java 与 Maven 接入](java.md) · [原始建议的 15 个方向及缺口](development-progress.md) · [各项接入与验收方法](project-review.md)

| 检查 ID | 使用实现 | 检测内容与边界 |
|---|---|---|
| npm-lock | 离线核对 npm v2/v3 锁文件 | 比对根依赖和精确版本，核对注册表条目摘要格式，不下载包 |
| java-schema | SQLite 内存库与 Java 语法树 | [核对有序 DDL、DTO、响应样本](java.md#数据库与响应样本) |
| load-test | 并发命令 | [短时验收](java.md#短时并发验收)，记录每次命令状态、耗时、P95 和吞吐量 |
| java-static | JDK 语法树 | 语法、空分支和可选的 Javadoc 规则 |
| java-quality | Maven 插件 | 按配置运行 Checkstyle、PMD、CPD 和 SpotBugs |
| java-coverage | JUnit 与 JaCoCo | 读取测试及覆盖率证据 |
| java-mutation | PIT | 读取变异测试结果 |
| java-vulnerabilities | OSV | 查询已声明的依赖版本，需要授权联网 |
| java-spring | SpringIndex | 核对 Spring 注解、权限和 Mapper |
| java-http | Java 与前端静态分析 | 对照请求路径和接口声明 |
| java-messages | 消息契约 | 核对 DTO 和 WebSocket 消息 |
| compose-links | 部署配置 | 对照 Compose 服务、端口、网络和 Nginx 引用 |
| twin-assets | 资源契约 | 核对 glTF 和 GLB 模型及其引用资源，示例的视频回归由 business-contracts 判定 |
| python-docs / black / ruff | AST、Black、Ruff | 中文 Google 文档基础规则、格式、语法及静态错误；不是 Google 全文认证 |
| parameter-docs | AST、tree-sitter、YAML节点、Expat、tomlkit/ConfigParser | Python/C++参数、YAML键、XML元素及属性内联注释、JSON参数表、TOML/INI逐项注释；兼容XML旧参数表，支持纯配置工程；不证明语义真实 |
| pyright | Pyright | 静态类型；缺存根保留诊断，动态行为仍需测试 |
| dependencies | 本项目 AST/import/include 规则 | 明确禁止的模块依赖，支持相对导入；不推断架构合理性，不检查动态加载 |
| security | Bandit | Python 安全模式；候选有误报，不覆盖完整攻击面 |
| secrets | detect-secrets | 指定文本范围的疑似凭据，只报位置/类型，不联网验证，不扫 Git 历史 |
| vulnerabilities | pip-audit | 完整固定 Python 依赖清单的已知漏洞；不覆盖 C++、ROS、系统包和未知漏洞 |
| crapper | 原版 crapper + 本次 coverage | 函数复杂度与真实覆盖率计算 CRAP，默认 CRAP>=10 报告 |
| dryer | 原版 dryer | 结构重复候选，默认相似度0.8/4行/20节点；零候选不等于无重复 |
| mutator | 原版 mutator 算子 + 本项目隔离执行器 | 每个变异重新测试，存活/未覆盖/预算不足分别记录；未用原版 worker 调度器 |
| cpp-docs / doxygen | tree-sitter-cpp + 官方 Doxygen | 中文基础说明、签名/参数文档警告、HTML/XML；宏不完整解析不能当通过 |
| cpp-build | CMake + CTest | 副本内新构建及非空测试，跳过项不算通过 |
| clang-tidy | clang-tidy | 本次生成编译数据库，编译器分析、bugprone、performance 规则 |
| cpp-complexity | Lizard | 函数圈复杂度；**没有可靠函数覆盖映射时不计算 C++ CRAP** |
| cpp-duplicates | jscpd | token 克隆候选，支持 C++；不同于 dryer 结构相似度 |
| cpp-coverage | GCC + gcovr | 新插桩、新测试、所选源码行覆盖；不混入 CMake 探针；不是正确率 |
| cpp-sanitizers | ASan + UBSan | 实际执行路径上的内存/未定义行为，UBSan 禁止错误恢复以免假通过 |
| cpp-thread | 单独 TSan 构建 | 测试实际触发的竞争；宿主不兼容返回错误，不能与 ASan 同构建 |
| cpp-mutation | 本项目有限二元算子后端 | 每项清理重编译再测试；**不是 Mull**，不覆盖其全部算子/宏/模板情形 |
| runtime-dependencies | Node 解析钩子 / 外部报告 | 已声明场景的实际模块图和分层边界；未执行分支不保证 |
| business-contracts | 隔离执行与声明式断言 | 按真实输出校验已声明业务条件；不自动推断缺失需求 |
| acceptance | 结构化验收协议 | 业务布尔判据、数值性能上限；需项目自己提供真实判据与测量 |
| config-contracts | 配置约束 | 核对类型、范围、枚举、字段关系和使用线索，单位和版本兼容性需人工确认 |
| python-cleanup / python-lock-order | Python 静态分析 | 识别清理遗漏和已登记锁的顺序冲突，动态调用和未登记锁需复核 |
| ros2-packages / ros2-parameters | 包清单与参数 | 核对依赖、接口登记、参数声明与配置，动态参数可能无法解析 |
| ros2-graph / ros2-launch | 通信与启动配置 | 核对静态端点、类型、QoS 和启动参数，重映射与外部节点需运行验证 |
| ros2-lifecycle / ros2-callbacks | 入口与调用链 | 检查启动退出顺序、阻塞调用和共享字段，未展开路径保留为证据 |
| resource-monitor | Linux 进程采样 | 峰值、连续线程观测、增长与首尾漂移，不能排除采样间隙内的峰值 |
| stability | 多轮隔离验收 | 多轮指标、故障恢复、消息流和状态序列，不能代替长时间单进程运行 |
| third-party | 离线依赖清单 | 核对文件树摘要、版本冲突和未登记源码，不能确认上游可信性 |
| doctor / compare / SARIF | 本项目 | 环境可用性、历史差异、可消费机器报告；不掩盖执行失败 |

GitHub 工作流负责执行检查和保留报告，不自动发布审查评论。

## 重要限制

- Google Python 全文、架构职责、单位、模型真实性、需求遗漏仍由 AI/人审查。
- Python 原 ub 工具只接收选定的 `.py`；无后缀入口不能悄悄忽略。
- Python 测量使用本工具解释器与显式 pytest 参数；禁用自动插件发现，所需插件用 `-p` 指定。
- 变异存活是待审查线索，可能等价；预算耗尽、没有有效变异、未覆盖均不能伪报通过。
- CMake 入口必须显式提供，ROS 全工程走项目验收入口；单个独立 C++ 测试不能代表所有插件。
- 隔离复制保护原路径上的源码；不是容器沙箱。测试可访问外部路径，需信任项目代码。
- 默认不专门分析 QML、shell、SDF/YAML 语义；项目验收可接入这些检查。
- 安全漏洞库请求失败、解析失败、空覆盖、空测试返回错误，不当作没有问题。

## 来源与版本

原三工具固定 Git 提交见 `requirements-ub.txt`，Python 直接版本见 `pyproject.toml`，
本机完整 Python 环境清单见 `requirements-lock.txt`，Node 锁见 `tools/package-lock.json`。
系统编译器和 Doxygen 受宿主环境管理，跨系统结果可能变化；诊断不应据此量化“正确率提升百分比”。
没有复制原 ub-mode 的完整 Skill，不承诺逐字实现其全部24条语义审查原则。

- [Google Python](https://google.github.io/styleguide/pyguide.html)、[Doxygen](https://www.doxygen.nl/manual/config.html)
- [ub-mode](https://github.com/unclebob/ub-mode)、[crapper](https://github.com/unclebob/crapper)、[dryer](https://github.com/unclebob/dryer)、[mutator](https://github.com/unclebob/mutator)
- [Pyright](https://github.com/microsoft/pyright)、[Bandit](https://github.com/PyCQA/bandit)、[detect-secrets](https://github.com/Yelp/detect-secrets)、[pip-audit](https://github.com/pypa/pip-audit)
- [Lizard](https://github.com/terryyin/lizard)、[jscpd](https://github.com/kucherenko/jscpd)、[clang-tidy](https://clang.llvm.org/extra/clang-tidy/)

第三方实现由安装器获取，本仓库不提交工具二进制；再次分发时仍应遵守各项目许可证。

## Qt 参数文档解析边界

C++ 参数检查识别独立行 `Q_OBJECT`、简单的
`Q_PROPERTY(TYPE name READ getter NOTIFY signal)` 及 `signals:`，
保留源码行号；注释和字符串中的同名文本不会作为宏处理。
复杂或多行属性宏仍可能产生解析错误，需要单独适配，不能当作已检查通过。
这只是参数文档解析支持，不代表执行 Qt 元对象编译器或验证信号槽行为。

参数检查另支持GZ_ADD_PLUGIN、GZ_ADD_PLUGIN_ALIAS、GZ_PHYSICS_ADD_PLUGIN独立注册调用，以及函数体中的成员指针调用和GNU声明尾部asm符号别名。只用于参数提取，不代表展开宏或验证编译器语义；未知错误继续报告。

Python 变异位置使用 coverage 的语句首行映射，避免多行表达式被误报未覆盖。
副本进程继承检测工具搜索路径，Python 源码导入路径仍仅包含副本及其 src。
副本隔离不是安全沙箱；工具路径继承不改变执行可信项目代码的授权边界。

组件注册另支持 `GZ_SIM_REGISTER_COMPONENT`。构造函数中具名类型参数的空默认初始化 `T value={}` 会在解析副本中补回类型，以绕过 tree-sitter-cpp 0.23 的缺失类型节点；不改写目标源码，不展开宏，不将其他语法错误视为通过。

## JavaScript/Vue/React 注释与契约

`frontend-docs` 接入 eslint-plugin-jsdoc，并补充中文说明和 Vue 静态 props/emits 检查。
`parameter-docs` 的 JS 分支复用参数规则，需要 --run-commands；简单内联回调豁免。
React props/组件/Hook 使用 JSDoc 契约；Promise、闭包、Effect 清理、slots 等语义需人工核对。
TypeScript/TSX 与 Vue TypeScript 注释采用编译器 AST 检查；详见 [类型与配置注释](typescript-standard.md)。动态依赖与声明式业务规则通过 [运行时契约](runtime-contracts.md) 接入。

## 前端质量检查

已接入 js-complexity、js-duplicates、js-coverage、js-types、js-dependencies、js-vulnerabilities 和 js-mutation。
工具、阈值、范围和 Vue script setup 变异限制详见 [前端质量门禁](frontend-quality.md)。
