# 核对一次工程检查的范围

在 Code Supervisor 仓库运行以下命令。把路径改成目标工程，执行自定义命令之前先审阅目标配置。

```bash
.venv/bin/supervisor doctor --verify
.venv/bin/supervisor check ../my_project --profile full --run-commands
```

默认的 doctor 只检查可发现性。Python 和 C++ 的 `--verify` 还会执行外部程序的版本查询，因此只应使用可信 PATH。Python 包显示安装版本。工具搜索顺序为当前解释器目录、仓库 .tools、PATH。PATH 中常见的外部虚拟环境路径会有警告。安装和更新仍通过 `bash scripts/bootstrap.sh` 完成。运行依赖系统提供的 venv、编译器和 Node 等基础工具。

## 分开运行开发版和固定扫描版

在另一个目录独立安装同版本的工具和依赖，包括 `.venv`、`.tools`、`node_modules`。两份安装不能共用这三个目录。开发时使用当前目录的 `.venv/bin/supervisor`。在开发目录完成本仓库的 full 检查后，可用该次成功的 report.json 固定扫描源码。

```bash
bash scripts/pin_scanner.sh ../code-supervisor-stable "$report"
JAVA_HOME=/path/to/jdk17 ../code-supervisor-stable/.generated/scanners/supervisor-stable check ../my_project --profile quick
```

脚本比对本机报告的配置与检查器文件哈希，在扫描安装中创建独立版本，再原子切换 `current`。已启动的进程继续使用原目录。旧版仍在使用时不要清理该目录或更新扫描安装中的共享依赖。只使用可信的本机报告。固定版本不代表已完成 CI 或发布验收。

## 读报告

分项开发进度及未完成工作见[原始建议对照表](development-progress.md)。

先看 report.html 或 report.txt 的范围摘要，再查 report.json。

- `completeness.states` 列出各项状态。候选项根据识别到的语言和包清单推断。通用检查还需确认项目是否有对应输入。配置过的检查以本次结果为准。
- `completed` 只统计配置中得到通过或失败结论的检查。错误、工具缺失、未执行、未配置和不适用均单列。`manual_review` 保留需要人工确认的参数位置。
- `completeness.coverage.configured_checks` 的分母是全部配置检查和自定义命令，包含其他模式的项目，分子是 completed。失败也算完成。`source_files` 的分母是入选及范围外的可识别源码数，不计显式排除、忽略目录和符号链接，分子是入选文件数。分母为零时 percent 为 null。两项都不代表测试行覆盖率或安全程度。
- `files` 是源码选择器选中的文件。各检查器可能继续缩小范围。`inventory.outside_source` 列出扫描根之外的已识别源码，可能包含第三方代码或示例。
- `inventory.excluded` 列出跳过的路径，包括符号链接和整个生成目录。`inventory.excluded_sources` 单列显式排除、构建产物目录和 vendor 中可识别的源码，不进入依赖缓存、版本库元数据或符号链接。`unclassified` 列出无法按已知类型分类的文件。
- `inventory.input_hashes` 记录源码、常见配置、构建文件和接口的 SHA-256。显式 exclude 过滤的源码仍可参与快照。检查前后有增删或内容变化时，`changed_inputs` 给出路径，门禁返回 2。两次快照无法发现中途改动后原样恢复的情况。

默认不因候选能力缺少配置而阻断。需要某项检查时在 `[required]` 中按模式列出。额外选项 `--strict-scope` 会在存在范围外源码或配置项未执行时返回 2，包括当前模式没有选择的项目。它不会把所有候选项强制设为必需项。

### 多模块工程的范围和诊断

`build`、`log`、`target`、`install`、`dist`、`coverage` 可能是业务目录。位于 src 之下或由 Git 跟踪的同名路径会进入源码识别。显式 exclude 和符号链接规则仍然生效。没有 Git 索引时，src 外的同名目录仍按产物处理。请同时核对排除清单和源码纳入率。

`diagnostic_summary` 记录原始诊断量、合并数及独立诊断量。前端文档和参数文档的相同诊断按路径、行列、规则、消息、严重度、例外状态及出现序号配对。风险记录中的 `issue_id` 和 `sources` 供定位及追溯，原始分项仍保留各自的诊断和门禁状态。路径及文件名只提供分类线索，`inventory.source_categories` 中的 project 表示未匹配压缩、第三方或生成标记，不能证明源码归属。

默认先看 `diagnostic_summary.project_total` 和 `project_by_kind`。未能匹配具体源码的诊断也保留在项目侧。明确的第三方目录及 `downloads/*-src` 等上游源码目录优先按第三方统计，其中的压缩资源不重复计数。其他压缩文件和生成文件分别列出。三类附录合计为 `external_total`，全量去重数为 `unique`。项目优先级分布见 `project_risk.project_priorities`。功能风险、人工复核、文档与配置警告分组展示，原始失败仍会影响退出码。

前端文档检查按文件就近寻找完整依赖。有前端包清单时，也会尝试使用工具目录已安装的依赖。`manifest.json` 的 `dependencyRoots` 记录选择结果。独立 ESLint 按配置所在目录分组执行，仍需提供可用的项目配置。检查不会下载依赖。ESLint 的无规则配置警告使用 `ESLINT-CONFIG-WARNING`。禁用内联配置仍然生效，真实语法错误仍记入未解析清单。

自动生成的 Maven 命令可通过 `java_source` 指明需要预先准备的 Java 源码目录。工具识别 POM 中显式配置的工程内路径，并为声明了生成阶段的插件保留 Maven 生命周期。缺少前置源码时返回执行错误，提示检查候选脚本。候选路径不代表脚本经过审核，下载、校验和转换仍由项目定义。运行项目前应审阅生成的配置。

Java 数组赋值方向、增强 for 循环首项返回类型判断和 JavaScript 浮点转换后的整数校验会产生人工复核提示。请根据接口约定核对混合类型集合、空集合及临界小数等输入。例如 `Number("9007199254740990.1")` 会丢失小数，即使通过安全整数检查也不能证明原始输入是整数。

Java 检查会把测试断言、后续统一抛错、拒绝或关闭调用、返回默认字面量的空 catch 列为人工复核，保留行号和处理依据。判断依据来自直接控制流，不根据变量名或注释放行。无法识别后续处理时继续报告 `JAVA-EMPTY-CATCH`。

### 自动识别测试

`init --detect` 和 `check --auto` 会核对 README 中反引号包围的命令及 GitHub Actions 的单行 run，支持带具体文件的 `node --test` 和带目录的 `python -m unittest discover -s`。识别的入口逐项进入 full 和 deep 的必需项。Node 以 TAP 输出，Python 使用 unittest 摘要。空跑、跳过、摘要缺失或数量不一致均不能通过。未匹配到的浏览器测试、外部服务及特定业务场景应单独配置。检测到 npm 清单和锁文件时会加入离线核对。

查看 `completeness.business_evidence` 了解契约、依赖、覆盖率与变异检查状态。候选检查需要项目提供真实输入与判据。没有 P0 或 P1 不能证明业务没有严重缺陷。

### 多阶段构建

在已审核的 `[[commands]]` 中声明 `inputs` 后，工具把这些文件复制到本轮工作目录，在副本中按顺序执行 `prepare`、`argv`、`verify`。只在指定 `--run-commands` 时执行。工作目录副本不能限制脚本对主机或网络的访问。每个阶段独立记录日志和时限，失败后停止。下例假设项目已提供准备和验包脚本，所需下载缓存也应列入输入。

```toml
[[commands]]
id = "java-build"
profile = "full"
inputs = ["pom.xml", "scripts", "downloads/source.tar.gz"]
prepare = ["{python}", "scripts/prepare.py"]
java_source = "generated/java"
argv = ["mvn", "-B", "verify"]
artifact = "target/app.jar"
verify = ["{python}", "scripts/verify.py", "target/app.jar"]
timeout = 180
finding_codes = []
```

独立 Maven 工程需要 `downloads/*-src/java` 时，若 POM 指定成品名、本地 Python 脚本声明缓存和校验步骤，且调用脚本明确包含准备与验包命令，草稿会写出对应步骤。存在歧义则保留建议。使用前先核对脚本与缓存，工具不会自动调用外层部署脚本。

准备后检查源码目录。构建前拒绝已有产物，构建后要求产物为非空文件，验包前后的 SHA-256 必须一致。具体的来源校验、转换和内容检查由项目脚本实现。

### 业务状态和数值边界

Java 首项返回检查可追踪同类中方法名和参数个数唯一的直接谓词调用。JavaScript 检查可追踪局部常量和简单的单参数转换函数。动态派发、外部调用和业务规则仍需用项目用例验证。

`business-contracts` 的 `assertions` 可加入以下条件。项目运行器需要输出实际状态序列和解析后的整数。

```json
[
  {"path":"/states","operator":"transitions","expected":{"initial":"idle","allowed":[["idle","running"],["running","done"]],"terminal":["done"]}},
  {"path":"/count","operator":"exact_integer","expected":"9007199254740993"}
]
```

轨迹须从指定起点开始，每一步都在允许列表中，且到达终态后停止。精确整数条件以十进制字符串声明期望值，拒绝有非零小数部分的期望值。实际结果必须是 JSON 整数，布尔值、字符串或浮点数均不通过。

## 测试计数和覆盖率

自定义测试命令可通过 `{junit}` 使用独立的本轮输出文件。例如在已有配置追加以下命令并按需加入 required。

```toml
[[commands]]
id = "unit"
argv = ["{python}", "-m", "pytest", "--junitxml={junit}"]
```

空用例、跳过用例、缺报告及退出码与失败记录矛盾均返回执行错误。没有占位符的命令仍按原退出码协议判断，不推测用例数。cpp-coverage 继续按行覆盖率设门槛。分支和函数统计来自所选文件的 gcovr 原始记录，缺少记录时显示未知。未覆盖行与函数见 `coverage_details`。

## ROS 2 静态核对

将 `ros2-packages` 和 `ros2-parameters` 加入原有 checks。默认从 full 开始。接口包可以单独启用前者。

```toml
[settings.ros2-packages]
paths = ["src"]

[settings.ros2-parameters]
source = "src/demo/src/node.cpp"
config = "src/demo/config/node.yaml"
node = "demo"
function = "declare_parameter"
require_usage = true
```

包检查核对包名、无条件构建依赖环、ament_cmake 的 project 名、字面量接口登记和分段。宏和动态列表需要构建验证。packages.json 记录包版本、声明的许可证和依赖，不能据此判断许可证兼容性。

参数检查一次绑定一个节点的扁平 YAML 和一个 Python 或 C++ 文件。可以指定参数包装函数名。重复 YAML 键、动态参数名或无法解析的源码会导致证据不完整。未覆盖的声明允许使用默认值，不能推断类型的调用会列入人工复核。此检查不推断 launch 参数覆盖或设备约束。

parameters.json 的 usage_lines 记录声明返回值在表达式中被使用、get_parameter 或 get_parameter_or 读取结果被接收及 C++ 输出参数形式的行号。without_usage 列出未见直接使用的声明，默认提示人工核对。示例开启 require_usage，缺少证据时产生 ROS-UNUSED。C++ 检查可从显式标量模板实参或同一语句块内先声明的局部变量推断类型。例如，若 port 声明为 const int，setting("cpu1_port", port) 会按整数核对 YAML。inferred_types 记录只能确定类型的参数。overridden_defaults 只记录已知具体值且被同类型配置覆盖的默认值。静态证据不能证明值最终被业务逻辑采用，跨文件读取及动态名称需单独核实。

## 重复验收与发布

将 `stability` 加入 checks，并按项目实际测量配置。以下命令、指标与限值仅作示例。

```toml
[settings.stability]
inputs = ["src", "tests"]
argv = ["{python}", "tests/measure.py", "{report}"]
report = "measure.json"
rounds = 3
timeout = 120
limits = { latency_ms = 50 }
```

每轮都从独立输入副本开始。测量程序需生成类似 `{"checks":{"ready":true},"metrics":{"latency_ms":12}}` 的新文件。每轮均核对布尔判据和有限指标上限，超时按单轮计算。重复启动不能验证单进程长期运行，持续负载和资源采样由测量程序实现。

`--profile stability` 执行 quick、full 和稳定性检查，要求 full 必需项和 stability 完成。`--profile release` 汇总所有模式及必需项，并要求非空的 `required.release`。两者都需要 `--run-commands` 授权。发布模式只执行配置中指定的检查，不会自行上传发布包。

同一张设置表中可增加 `minimums = { throughput = 40 }`，测量程序同时在 metrics 中写入 throughput 实测值。acceptance 和 stability 均支持上下限，恰好等于边界时通过。stability 仍要求非空 limits。单轮报告的 measurements 包含实测值及上下限，多轮报告的 metrics 包含最小值、峰值和从 1 开始的越界轮次 failed_rounds。

在 `[settings.acceptance]` 或 `[settings.stability]` 中可用 `required_checks = ["ready", "reconnect"]` 指定每轮必须报告的布尔判据。漏报任一项时检查不完整，任一判据为 false 时验收失败。未配置该列表时仍核对报告中所有判据，但无法推断有无漏报。报告必须是本轮生成的普通 JSON 文件，重复键、空白判据名、非有限数值及链接替换都会导致错误。

## ROS 2 多包 C++ 检查

先加载目标 ROS 2 发行版的环境，确认 `colcon`、CMake 和所选分析器可用。以下是独立的两包配置。接入已有项目时，把需要的检查名和设置合并到原配置中。

```toml
version = 1
source = ["src"]
checks = ["cpp-build", "clang-tidy", "cpp-coverage", "cpp-sanitizers"]

[settings.cpp-build]
inputs = ["src"]
colcon_packages = ["alpha", "beta"]

[settings.clang-tidy]
inputs = ["src"]
colcon_packages = ["alpha", "beta"]

[settings.cpp-coverage]
inputs = ["src"]
colcon_packages = ["alpha", "beta"]
files = ["src/alpha/main.cpp", "src/beta/main.cpp"]
minimum = 90

[settings.cpp-sanitizers]
inputs = ["src"]
colcon_packages = ["alpha", "beta"]
```

运行 `supervisor check . --profile full --run-commands` 可构建、测试、分析并采集覆盖率。使用 deep 时还会运行上例的 ASan 和 UBSan。需要 TSan 时单独启用 `cpp-thread`，使用相同的输入和包列表。各检查器从独立副本重新构建，不使用工作区已有的 build 或 install。

- `colcon_packages` 只填需要分析的 CMake 包名。工具通过 `--packages-up-to` 构建依赖。纯接口包等依赖保留在 inputs 中，无独立编译数据库或测试时不要把它们当作 C++ 测试目标。显式目标缺少编译数据库会报错。
- colcon 模式默认在副本的 src 下发现包。工作空间布局不同时设置 `cmake_source`。源码依赖的外部目录也必须显式加入 inputs。`jobs` 控制并行构建的包数，`configure_args` 接受 CMake 的 `-D` 变量。超时分别作用于构建和各包测试。
- 每个目标包独立执行 CTest 并核对 JUnit，空测试、跳过项或退出码矛盾会阻断检查。测试数以 CTest 入口计。只运行包已注册的测试，无法证明每个 ROS 节点都已启动。
- 覆盖率按源码最近的 package.xml 归属包。每个目标包都需有选中的可执行源码行。报告中 `package_coverage` 给出各包的行覆盖率，`minimum` 仍按全部所选可执行行加权后的总体结果判定。仅声明的头文件可能没有覆盖记录，应在项目中明确需要测量的文件。
- 不设置 `colcon_packages` 的检查沿用原有单个 CMake 入口。`cpp-mutation` 支持相同的多包配置，每次变异在新的工作空间重新构建所有目标包并逐包测试。测试总数变化或多包构建失败时保留错误状态。存活变异需要复核，测试数量一致不能证明用例完全相同。

## ROS 2 话题、服务和启动参数

将 `ros2-graph` 与 `ros2-launch` 加入项目原有的 checks。两项从 full 起运行，只解析源码，既不启动节点也不导入启动脚本。

```toml
[settings.ros2-graph]
require_peers = true

[settings.ros2-launch]
files = ["src/demo/launch/demo.launch.py"]
```

`ros2-graph` 默认读取所选 Python 与 C++ 源码。用 files 限定扫描范围时，应一并提供声明类型别名的头文件。检查器按名称字面量匹配发布者和订阅者、服务端和客户端。它支持 Python 直接导入的别名、范围内唯一的 C++ using 别名，以及同一 Python 类里直接传入服务类型和名称后缀的简单客户端包装方法。重复调用会产生多条端点记录，话题和服务名称分别去重。详见本轮报告目录下的 `ros2-graph/endpoints.json`。

- 同名接口类型冲突或话题可靠性、持久性不兼容会产生诊断。规则依据 [ROS 2 Jazzy 的 QoS 兼容性说明](https://github.com/ros2/ros2_documentation/blob/jazzy/source/Concepts/Intermediate/About-Quality-of-Service-Settings.rst)。当前仅识别常用的队列深度、传感器预设和显式策略。
- 缺少对端默认列入人工核对项。仅当所选源码应包含全部通信双方时才开启上例的 require_peers。已识别调用的动态名称、类型或话题策略无法确定时报告执行错误。
- 名称重映射、命名空间、条件编译、动态分派、命令行覆盖、其他 QoS 策略及实际通信仍需运行验证。测试程序中的客户端可以帮助核对类型，不能证明部署时存在该客户端。

`ros2-launch` 默认扫描文件名以 .launch.py 或 _launch.py 结尾的 Python 文件。它逐文件核对入口、重复参数声明、没有本地声明或默认值的引用，以及字面量默认值与 choices 的冲突。使用父级传参或条件分支时需结合实际启动链路复核。此检查不验证可执行文件和硬件是否可用。

## ROS 2 回调与运行资源

将需要的检查器加入工程原有的 checks。下例的路径、时长和资源上限仅供演示，需按目标机器和负载调整。

```toml
[settings.ros2-callbacks]
files = ["src/demo/node.py", "src/demo/helpers.py", "src/demo/server.cpp"]
guard_locks = ["self.state_lock"]

[settings.resource-monitor]
inputs = ["workload.py"]
argv = ["{python}", "workload.py"]
interval_ms = 100
min_seconds = 30
timeout = 60
limits = { rss_mib = 256, threads = 8, open_fds = 64, cpu_percent = 150 }
```

这项检查从 full 起解析定时器、订阅和服务回调。将回调入口和相关实现都放入 files，或省略该项扫描选定范围内全部 Python 和 C++ 源码。没有注册点或已识别的回调入口无法定位时会报告错误。

- Python 支持普通函数、显式导入和别名、同一类的 self 或 cls 方法以及 lambda。异步辅助函数只沿直接 await 追踪。C++ 支持内联 lambda、普通具名回调和简单的 std::bind 成员函数绑定，按命名空间和类限定名查找实现。
- C++ 支持按类成员声明追踪单层对象、原始指针、std::unique_ptr 和 std::shared_ptr 调用。相同类字段由不同注册点读写时提示 ROS-SHARED，识别同块内先声明的单锁 std::lock_guard 和 std::scoped_lock。仍需核对对象身份、别名、可提前解锁的守卫和实际并发条件。
- 检查器也关注无显式退出的常量循环、形如 while not ready() 的无参重试以及 Python 未给出时限的直接 wait。已有退出语句不能证明一定终止，条件函数和外部调用可能自带超时。
- 发现 time.sleep、线程 join、C++ wait 等潜在阻塞时，ROS-BLOCKING 标在实际调用位置。报告列出注册点和逐步调用位置。每个入口按函数及持锁状态保留一条最短路径。请结合等待时限、回调分组和执行器线程数复核。
- 当同一文件中有 `auto n = std::make_shared<N>(...)` 和 `rclcpp::spin(n)`，且 N 直接公开继承 rclcpp::Node 时，检查器可识别默认互斥组内以 `[this]` 捕获的内联回调。报告结果中的 `serialized_accesses` 按注册点对保留字段、注册序号和 spin 行号。静态成员可能跨实例共享，条件中遮蔽或改写节点变量也会破坏关联，这些情况保留复核。显式指定回调组、执行器不明或第三个注册点仍可能并发时，保留相应的 ROS-SHARED 复核。此判断仅覆盖已关联的回调，不覆盖独立工作线程。
- 同一 Python 类的不同注册点访问相同 self 字段且至少一方写入时，ROS-SHARED 提醒人工复核。写入包括直接赋值、下标更新和部分容器修改方法。可选的 guard_locks 声明实际使用的锁。两端在 with 或 async with 中持有共同声明锁时不提示该对访问。每个字段只展示首对可疑访问。调度和实例身份仍需人工确认，提示不改变退出码。
- `ros2-callbacks/callbacks.json` 逐个保存注册点、已展开调用、阻塞路径和未展开调用。结果中的 calls 按注册点与持锁状态统计调用记录，同一位置可能重复计数。未展开项包括外部库和无法唯一关联的目标。语法树不完整时列出 unparsed_files，保留其余文件的分析证据并返回执行错误。动态分派、重载选择、宏、别名和运行期替换可能导致漏报或误报。分析不执行项目代码，不能证明实时性或线程安全。

`resource-monitor` 默认在 deep 下通过 `--run-commands` 启动可信命令。请直接运行被测进程，避免用包装脚本启动子进程。检查器在 inputs 的副本中运行命令，副本不能隔离网络、设备或其他系统副作用。

- Linux 需要可读的 procfs。每次采集主进程的常驻内存、线程数、打开的文件描述符数和区间 CPU 使用率。单核满载为 100%。逐次记录保存在 `resource-monitor/resources.jsonl`。
- 至少配置一个非负上限。任一采样峰值超过对应上限会产生 RESOURCE-LIMIT。采样周期默认 500 毫秒，最小 10 毫秒。至少需要两次有效采样，最后一次采样时间需达到 min_seconds。命令异常退出、超时或采样不足会报告错误。
- 结果仅覆盖本轮主进程，可能漏掉两次采样之间的尖峰。长期泄漏和实际硬件负载仍需专项验证。

## 持续增长、故障恢复与锁顺序

以下示例将 `resource-monitor`、`stability` 和 `python-lock-order` 加入原有 checks 后使用。请替换同名设置表，避免重复定义。执行 `supervisor check . --profile stability --run-commands` 前请核对脚本和数据来源。示例假定 soak.py 能持续运行超过 24 小时并自行正常退出，replay.py 在测试环境中模拟故障并写出本轮 JSON 报告。

```toml
[settings.resource-monitor]
profile = "stability"
inputs = ["soak.py"]
argv = ["{python}", "soak.py"]
interval_ms = 5000
min_seconds = 86400
timeout = 87000
limits = { rss_mib = 512, threads = 12, open_fds = 128 }
window_samples = 120
growth_limits = { rss_mib = 16, threads = 2, open_fds = 5 }

[settings.stability]
inputs = ["replay.py"]
argv = ["{python}", "replay.py", "{report}"]
report = "result.json"
rounds = 3
limits = { queue_peak = 100 }
recovery_ms = { disconnect = 5000, timeout = 2000 }

[settings.python-lock-order]
files = ["src/worker.py"]
locks = ["self.queue_lock", "self.state_lock"]
```

- 每 120 个样本组成一个不重叠窗口，约 10 分钟。每增加一个完整窗口，取最近三个窗口各自的中位数。连续上升且第三个与第一个之差超过阈值时报告 RESOURCE-GROWTH。默认窗口为 5 个样本，不足三个完整窗口会报错。尾部零散样本只计入峰值。报告的 growth 保留最大持续增量、对应中位数和结束样本编号。缓慢增长、间歇增长或负载变化需要结合原始记录复核，不能据此认定泄漏。
- 进程应预留至少一个采样周期及调度余量再退出。延长观测时需同步调整 min_seconds、timeout 和脚本运行时间，并为逐条采样日志预留磁盘空间。
- 每轮 replay.py 都应写出 checks、metrics 和 recovery。例如下列时间来自该轮同一单调时钟，单位为毫秒。每个配置场景都必须满足故障发生、检测、恢复的先后顺序。恢复耗时从故障发生算起，报告显示各轮最慢值。缺失或无效时间会报错，超限产生 RECOVERY-TIMEOUT。项目脚本负责模拟故障并确认恢复后数据有效，工具仅核对所交证据。

```json
{
  "checks": {"fresh_after_reconnect": true, "timeout_handled": true},
  "metrics": {"queue_peak": 7},
  "recovery": {
    "disconnect": {"fault_ms": 100, "detected_ms": 180, "recovered_ms": 900},
    "timeout": {"fault_ms": 1500, "detected_ms": 1700, "recovered_ms": 1800}
  }
}
```

`python-lock-order` 在 full 起检查 with 和 async with 中嵌套获取指定锁的顺序。只在所选文件内同名表达式代表同一把锁时合并分析。未定位的锁会报错，首个循环等待路径会产生 LOCK-CYCLE 并标出各处获取位置。显式 acquire、跨函数调用、可重入性和实际线程调度仍需人工确认。C++ 数据竞争需另行配置 cpp-thread 并运行对应测试。

报告的 `completeness.runtime_gaps` 列出缺少有效结果的运行风险检查，包括已检查峰值但未设置增长阈值的情况。缺口提示本身不改变退出码，已执行且发现问题的结果仍列在失败项中。

## 异常清理与风险处理顺序

把 `python-cleanup` 加入 checks，从 full 起扫描所选 Python 文件。可在 `[settings.python-cleanup]` 下用 files 指定范围。

- PY-CLEANUP 检查直接把 open、io.open 或 builtins.open 结果赋给单个变量的写法。优先使用 with。若先赋值，检查器识别紧邻的 with 接管、立即关闭、直接返回句柄或紧邻的 try 且 finally 首句关闭。先处理数据再顺序关闭时，处理中途的异常可能跳过关闭。其他所有权移交和复杂清理路径需人工复核。
- PY-SILENT-EXCEPT 检查仅含 pass 或省略号的裸 except、Exception 和 BaseException 分支。请限定预期异常并明确处理失败。

每次检查都在 report.json 的 risks 字段和文本、网页报告中列出建议顺序。优先级只用于分派复核工作，原检查的退出码和例外规则保持不变。

| 顺序 | 建议处理 |
| --- | --- |
| P0 | 先处理执行错误或本轮要求执行却未执行的检查，恢复有效证据 |
| P1 | 优先排查阻塞、循环持锁、资源超限与持续增长、恢复超时、显式错误级诊断和没有明细的失败 |
| P2 | 修复其他诊断，例如异常清理问题 |
| P3 | 复核共享访问、其他人工项目和已接受例外 |

检查范围外的候选能力仍单独显示。风险列表为空不能证明未执行的能力通过。

## 混合 C 和 C++ 工程

安装 quality 或 cpp 依赖时需包含 tree-sitter-c。文档、参数文档、ROS 通信图和回调扫描默认使用 C 语法读取 .c，其他文件使用 C++ 语法。未指定语言且 .h 无法按 C++ 完整解析时再尝试 C。两者均失败仍计入未完整解析文件。

若回调调用依赖宏，可在已有的回调配置中增加一项。此模式需要可信工程、可用的 GNU cpp 和 `--run-commands`，只对回调检查生效。

```toml
[settings.ros2-callbacks]
compile_database = "build/compile_commands.json"
```

- 使用匹配翻译单元的语言、宏定义、头文件目录、强制包含和部分编译选项。相对工作目录从数据库所在目录解析。工具只运行 cpp，不执行数据库中的编译命令。原始预处理输出保存在本轮证据目录，可能包含头文件内容。
- 编译数据库、工作目录和显式包含目录应位于工程内。请预先生成构建所需头文件。系统工具链、交叉编译器内置宏、插件及响应文件无法完整复现。无法支持的编译选项、预处理失败或同一文件产生冲突内容会报告错误。
- 回调结果中的 compilation 记录数据库摘要、采用的条目和成员文件。raw_files 列出没有预处理结果而用原始源码分析的文件。languages 记录实际解析语言。使用行标记还原源位置，复杂宏展开和跨文件拼接仍需对照编译器结果确认。

## ROS 2 Action、回调绑定与节点退出

ros2-graph 分开匹配同名的话题、服务和 Action。支持 Python ActionClient、ActionServer 的直接构造，以及 C++ rclcpp_action::create_client 和 create_server 的常见节点参数形式。名称或类型不能静态解析时需复核。require_peers 同样作用于 Action。ros2-packages 额外按 msg、srv、action 各段检查基本字段声明形状和段内重名，不能代替接口生成器。

ros2-callbacks 对同一语句块上一句新建的空列表，识别将 append 直接传给订阅的写法。报告保留 ROS-LIST，提示核对积压风险。其他动态绑定仍需可验证的入口。

把 ros2-lifecycle 加入 checks，从 full 起检查同一作用域内直接调用的 init、spin 与 shutdown 或 try_shutdown。建议明确列出入口文件，指定文件未发现入口时返回执行错误。未指定 files 时扫描所选源码，至少要有一个可识别入口。此规则核对源码顺序，不能验证异常路径、独立执行器和托管节点状态转换。

```toml
[settings.ros2-lifecycle]
files = ["src/demo/main.cpp", "src/demo/view.py"]
```

## 生成工程草稿和检查跨参数关系

在目标目录运行 `supervisor init --detect`，也可指定项目目录。该操作只读取文件并新建 supervisor.toml，不覆盖已有文件。草稿按源码、包清单和构建线索选择基础检查，并将需要确认的工具写成建议注释。请审阅生成的范围并配置实际 tests 命令。工具不会推断 ROS 发行版、安装依赖或执行项目代码。

将 config-contracts 加入 checks，使用以下显式规则检查工程内 YAML、JSON 或 TOML。路径按点分隔，只支持映射中的键。所有规则指定的字段都是必填项。类型为 integer、number、string 或 boolean。数值支持闭区间 min、max 和相对于另一字段的 gt、ge、lt、le 比较。choices 是同类型候选值列表。重复键会报告执行错误。

```toml
[settings.config-contracts]
config = "settings.yaml"
rules = [
  {path = "node.poll_ms", type = "integer", min = 10, max = 1000},
  {path = "node.stale_ms", type = "integer", gt = "node.poll_ms"},
  {path = "node.mode", type = "string", choices = ["slow", "fast"]}
]
```

## 多进程稳定性采样

在已有的 settings.resource-monitor 中设置 `process_group = true`，检查器会对本次命令的新进程组采样。可设置 `min_processes = 2` 要求至少一次同时观测到两个活跃进程。limits 和 growth_limits 还可设置 processes。进程数量包含主进程。主进程须等待同组子进程退出，发现仍有活动进程时会报错并触发该组清理。

逐次记录的 members 保存参与进程的 PID、启动时钟计数、CPU 增量、常驻内存、线程和文件描述符数量。CPU 按进程身份累计观察到的增量。常驻内存之和可能重复计算共享页。已脱离进程组或在采样间隙内结束的工作负载可能漏计。最小进程数只能核对并发数量，进程身份和业务正确性仍需项目验收。默认仍仅监测主进程。

## 第三方源码清单

使用 `supervisor vendor-hash external/demo-1.0` 计算一个已独立核实来源的目录摘要。将 third-party 加入 checks 后按下面的结构配置，每个直接子目录登记一次。示例中的全零摘要须替换为实际审核过的基线。不要在报告变化时自动更新摘要。

```toml
[settings.third-party]
directory = "external"

[[settings.third-party.packages]]
name = "demo"
folder = "demo-1.0"
version = "1.0"
source = "https://example.org/demo"
license = "MIT"
license_file = "LICENSE"
sha256 = "0000000000000000000000000000000000000000000000000000000000000000"
```

摘要包含按相对路径排序的全部普通文件。每一项使用 8 字节大端路径长度、UTF-8 路径及文件内容的 SHA-256 二进制摘要，再计算整个序列的 SHA-256。文件时间和空目录不计入。拒绝符号链接及非常规文件。检查范围为登记目录下的源码树，依赖根目录的散文件不作为独立包。

检查器报告未登记或缺少的目录、同名多版本、许可证文件缺失或为空、文件内容及名称变化。版本、来源、许可证标识为项目声明，离线检查无法证明上游真实性、许可证兼容性或没有已知漏洞。

## 两次检查的趋势与依赖变化

运行 `supervisor compare before/report.json after/report.json` 查看 trends。只有项目、范围、策略、工具链和检查模式可比，且两轮快照有效时才计算变化。各检查还需两轮均执行完成。metrics 中 delta 为新值减旧值，覆盖率差值以百分点计。可用指标包括测试数、覆盖率、各包行覆盖率、分支与函数覆盖率、资源峰值和最慢恢复时间。只比较两轮均有的有限数字，缺测不补零。

dependencies 比较报告内记录的 Python 导入、C/C++ 直接 include 和前端架构依赖，按来源和目标去重。新增关系需结合分层约束复核，关系变化本身不修改门禁结果。unavailable 列出未能进行有效比较的检查。缺少旧版依赖记录时不能推断全部依赖刚刚新增。

cpp-coverage 完成后在本轮 cpp-coverage/coverage.html 中列出各文件的可执行行、命中次数和分支。报告不嵌入项目源码，未执行行以红色显示。

## 多项目检查与分发包验证

安装全套开发依赖后执行 `bash scripts/verify-examples.sh`。脚本复制四个示例到临时目录，复用本仓库安装的工具和前端依赖，分别运行 deep。Python 与 C++ 示例同时启用严格范围检查。契约与前端示例另用 `examples/frontend-static.toml` 对整个示例目录执行文档、复杂度和严格范围检查，包含测试及可识别的脚本配置。应用覆盖率和变异测试仍以业务源码为目标。results.tsv 中以 -static 结尾的两行对应补充检查。任一示例返回非零时脚本失败，其余示例仍会运行。各项目日志、独立报告和 results.tsv 保存在 .generated/examples 下的本次目录。前端依赖审计需要网络。脚本在移除隔离副本前生成 summary.json，核对每份报告的工作目录、模式、配置与输入指纹、检查结果和合并后的文件清单。汇总失败时返回 2，errors 按示例列出原因。文件纳入统计仅表示至少进入一次扫描。

安装 release 依赖后执行 `bash scripts/verify-release.sh`。可通过环境变量 PYTHON 指定外层解释器，需要支持 --python 参数的 pip。脚本构建源码包和 wheel，使用 Twine 严格检查，从源码包重建 wheel，在工程外新建不继承系统包的环境并安装。检查轮内模块、初始化、目录摘要和 Python、前端、TOML 规则。产物及 SHA256SUMS 默认保存在 .generated/release。脚本不执行外部发布。

## 本机 ROS 2 并发验收

在安装 ROS 2 Jazzy、rclpy、std_msgs 的 Linux 主机上，从仓库根目录执行以下命令。示例使用系统 Python 运行探针，使用仓库虚拟环境运行检查器。

```bash
source /opt/ros/jazzy/setup.bash
.venv/bin/supervisor check scripts/ros_loopback --profile full --strict-scope --run-commands
```

临时发布节点向随机话题发送本轮唯一标识，接收节点的两个互斥回调组通过双线程执行器运行。只有两个回调收到正确消息、同时抵达屏障并记录两个不同线程时才通过。节点发现限制在本机。通过结果仅证明本次调度发生重叠，无法排除业务代码的数据竞争。探针不会连接 PLC。

## 连续采样与重复恢复事件

在 resource-monitor 中可指定 `max_sample_gap_ms`，整数毫秒，必须大于 `interval_ms`。报告记录最长观测间隔，包含启动至首次采样和末次采样至检测到退出的时间。间隔超限时证据不完整，检查返回错误。采样只能捕捉实际观测到的资源值。

acceptance 和 stability 均可设置 `recovery_ms = { reconnect = 500 }` 及 `min_recoveries = { reconnect = 2 }`。下例仅展示报告中的 recovery 字段。原有单事件对象仍然有效。每个场景内各次事件须使用同一时间基准，故障开始时间递增且事件不重叠。逐次核对时限并汇总最慢恢复耗时，缺少记录时报告错误。

```json
{"recovery":{"reconnect":[
  {"fault_ms":0,"detected_ms":10,"recovered_ms":160},
  {"fault_ms":300,"detected_ms":330,"recovered_ms":750}
]}}
```

## 先读项目风险概览

每次检查都在当次报告目录生成 `risk-summary.txt`。其中的执行通过、检查发现问题、执行错误、应执行但未执行、本模式未选择和不适用分别统计。原始失败即使有已接受的门禁例外也会保留。需要自动汇总时读取 `report.json` 的 `project_risk` 和逐条 `risks`。

1. 优先补齐 P0 执行证据，再核对 P1 运行时诊断和 P2 常规问题。P3 需要人工复核。
2. 用 `inventory.scope_gaps` 核对遗漏目录、语言和示例文件，另查 `excluded` 和 `unclassified`。确认归属后修改项目的 `source` 并用 `--strict-scope` 复查。严格模式也会阻断已配置但未执行的检查。
3. 按 `completeness.recommendations` 的依据核对候选能力。先确定项目适用性和依赖，再决定是否修改配置。未配置的候选项不会自动执行。
4. 资源监控可设 `drift_limits` 比较首尾窗口，单位沿用峰值指标。主进程需要持续多线程负载时，同时指定 `min_threads`、`min_thread_seconds` 和 `max_sample_gap_ms`。采样不能代替线程竞争检测。

## 验收修复前后的风险变化

保留同一工程目录、同一配置和检查模式的两次独立报告。执行以下命令，将路径换成两次实际报告位置。

```bash
.venv/bin/supervisor compare before/report.json after/report.json --acceptance-report acceptance.txt
```

输出 JSON 的 `acceptance` 字段和新建的文本记录分别保留验收结论、P0 至 P3 数量变化、诊断差异与人工复核范围。已有文本不会被覆盖。检查缺失、模式不同或快照不可比时，验收将消失的诊断归入待验证。普通比较成功退出只说明报告已生成，验收结论见 `acceptance.verdict`。`--fail-on-new` 仍按增量门禁处理。

使用 colcon 时，CTest 子进程加载本轮生成的 `install/local_setup.bash`。对于 `cpp-thread` 和 `cpp-sanitizers`，可在 `files` 显式列出要求独立插桩的实现文件，核对 `instrumented.json` 中每个文件的编译变体数量。头文件通常没有独立编译条目。编译证据和运行结果需要分别核实。

## 多包检测与分支补测

保留默认全工作区检测的结果。如果接口依赖将检测运行库带入未插桩的 Python 宿主，可以在单独的诊断配置中为 `[settings.cpp-sanitizers]` 设置 `instrumentation_scope = "targets"`，同时声明 `colcon_packages` 和 `files`。仅指定 CMake 工程收到插桩选项，工程名必须对应包名。依赖仍参与构建。必须核对 `instrumented.json`，单包结果不能替代全工作区结果。

运行环境不兼容时核对 `*-runtime.json` 的测试名、平台与错误类别。检测器报告含进程标识的泄漏时，`*-leaks.json` 按进程列出可解析的分配记录和栈线索。分配栈不直接说明泄漏责任。避免把全局预加载运行库当作通用解决办法。

`cpp-coverage` 的 `branch-plan.json` 保留文件、行号和合并后从零开始的分支索引。优先补测未执行行和普通部分覆盖条件，再核对编译器标注的异常分支。不要从索引直接推断真假方向。实际分支覆盖率以复跑为准。

## 跨进程消息流验收

在 `[settings.acceptance]` 或 `[settings.stability]` 中可增加以下配置。

```toml
ros_flows = { loopback = { nodes = ["source", "sink"], min_messages = 5, min_processes = 2 } }
```

项目报告在 `ros_flows.loopback` 提供按节点顺序排列的记录数组，每项包含节点标识 `node`、正整数进程号 `pid` 和实际收到或发出的字符串标识列表 `messages`。首节点需提供足量且唯一的本轮标识。其他节点的标识必须数量、内容和顺序一致。若需验证消息内容，项目应将内容摘要纳入标识。进程数按同一主机 PID 命名空间核对。

本机并发探针还会启动独立发布进程，发送五个随机标识，用接收节点记录的序列验收。该探针仅证明本次测试路径的观测结果，无法推断其他节点、跨主机通信或部署负载的情况。

## TSan 运行环境对照

运行 `.venv/bin/python scripts/verify_tsan.py --compiler g++ --rounds 3`。脚本在临时目录生成同步和故意竞争的两个小程序，使用相同的线程检测参数构建。同步程序必须干净退出，竞争程序必须出现数据竞争警告并返回指定错误码。任一轮不符合预期即返回 2。此对照不能替代业务测试。

本机默认环境遇到地址映射冲突。仅在可信的隔离测试环境中，对临时对照和驱动检查进程树使用相同的固定地址布局复测。固定布局降低进程地址随机化保护，不用于生产服务，不调整系统全局参数。请分别保留默认条件和诊断条件的结果。

## ROS 2 接口和受管节点

在已审核的版本上运行 `ros2-packages`，确认检查通过后，将输出的 `interface-snapshot.json` 保存到工程的版本库。后续检查使用固定参考文件，避免用当次结果覆盖基线。

```toml
[settings.ros2-packages]
paths = ["src"]
interface_baseline = "contracts/ros-interfaces.json"
```

比较范围为已发现的 ament_cmake 包。新接口可加入，删除、改名或改变已有声明会失败。消息、服务和动作保留字段顺序、常量、默认值与分段，忽略空行、行首尾空白和引号外的行注释。IDL 只对比去除首尾空白后的非空行。内部空格变更可能触发复核，仍需单独验证序列化兼容性。

在 `acceptance` 或 `stability` 中配置 `ros_managed_nodes = ["/controller"]`，由测试命令在报告的 `ros_states` 中记录该节点从 `unconfigured` 开始的稳定状态，每次转换记录一次，省略中间态。支持配置、激活、停用、清理与关闭的正常路径。若要求必须激活或结束于指定状态，同时设置 `ros_states` 的完整预期序列。检查器不直接订阅节点。

## 同一次运行检查资源与恢复

在已有的 `[settings.resource-monitor]` 中加入下列配置，将 `{report}` 作为命令参数传给工作负载。

```toml
recovery_report = "events.json"
recovery_ms = { pause = 500 }
min_recoveries = { pause = 3 }
```

命令在副本中新建报告，按验收协议将三组 `fault_ms`、`detected_ms`、`recovered_ms` 放入 `recovery.pause` 数组。使用同一单调时钟的毫秒值，每组按顺序记录，场景内各次不能重叠。示例中每次从故障发生到恢复最多 500 毫秒。报告缺失、次数不足或复用旧文件均为执行错误。

## 阅读 C++ 运行时诊断

在 `report.json` 中找到 `cpp-sanitizers` 或 `cpp-thread` 的 `findings`。每个测试按检测器归类，同一类中的多次事件可在 `events` 数组逐条查看。

| 事件 | 核对方式 |
| --- | --- |
| `null-pointer`、`heap-use-after-free`、`stack-use-after-scope` 等 | 查看访问行，若有 `released_at` 和 `allocated_at`，对照释放和分配的调用栈 |
| `data-race` | 对照 `accesses` 中两次访问的线程、读写方向和字节数，核实共享数据的同步条件 |
| `lock-order-inversion` | 对照 `cycle` 和 `acquisitions` 中的持有锁与新获取锁，在同一次日志内核实锁顺序 |

这些字段来自实际运行日志。栈帧按已选源码路径后缀匹配，若外部库有同名路径，请结合原始栈核实。缺少匹配位置或明细时仍保留检测器告警。锁环只提示可能发生循环等待。未执行的分支和线程交错需要单独验证。

插桩测试的 CTest 用例异常终止可产生 `CTEST-ABNORMAL`，请在对应包的 XML 和日志中查看原因。对于直接执行的 POSIX 命令，若进程收到终止信号，结果会保留负返回码和 `signal` 名称。普通非零退出码沿用项目配置，不据此推断信号。

## PLC 链路重连

在已有的 `[settings.acceptance]` 或 `[settings.stability]` 下设置 `plc_links = { cpu1 = { max_reconnect_ms = 2000, min_reconnects = 1 } }`。每轮验收命令在原有 JSON 报告中加入同名链路记录，例如下面的片段。

```json
{
  "plc_links": {
    "cpu1": [
      {"state": "ONLINE", "at_ms": 0},
      {"state": "TIMEOUT", "at_ms": 100},
      {"state": "BACKOFF", "at_ms": 150},
      {"state": "ONLINE", "at_ms": 360}
    ]
  }
}
```

每条链路从在线开始，使用同一时钟严格递增的毫秒值。首次 TIMEOUT、DISCONNECTED 或 BACKOFF 开始计时，直到下次 ONLINE，上例为 260 毫秒。重试不重置计时。结束时仍离线或超过上限会失败，观测无效或未产生足够的重连样本会报告检查不完整。每个独立连接会话分别记录，不能跨进程拼接时间。此检查只读取命令输出，不主动连接 PLC。

## 故障检测和恢复分段计时

可在 `acceptance`、`stability` 或 `resource-monitor` 的配置中分别设置各阶段时限。下例要求命令在每轮隔离副本中实际注入至少三次 pause 故障。使用资源监控时还需指定 `recovery_report`。

```toml
recovery_ms = { pause = 500 }
detection_ms = { pause = 100 }
restore_ms = { pause = 200 }
min_recoveries = { pause = 3 }
```

项目命令在报告的 `recovery.pause` 中按时间顺序写入每次故障的三个时间戳。使用同一单调时钟，单位为毫秒。检查器不主动向现场设备注入故障。

| 设置 | 起止点 |
| --- | --- |
| `recovery_ms` | 故障发生 fault_ms 至恢复 recovered_ms |
| `detection_ms` | 故障发生 fault_ms 至检出 detected_ms |
| `restore_ms` | 检出 detected_ms 至恢复 recovered_ms |

分段时限可选，场景必须配置总时限。每次事件各自判定，等于上限允许通过。结果分别记录三个最大值，它们可能来自不同事件，不能把两个阶段的最大值相加作为全程最大值。测试应将业务数据重新可用的时间作为恢复点。

## 多服务项目复核

自动草稿从各模块的 `src/main/resources/application.yml` 或 `.yaml` 读取 Spring 应用声明，将服务目录和 Mapper XML 写入内联 `contract`。原有 JSON 清单仍可使用。存在唯一网关和前端源码时，草稿加入 `java-http`。网关可以来自独立 YAML，也可来自文件名含 config 的 SQL 中唯一的 Nacos 网关 YAML 记录。只识别单行、单条记录的 MySQL `INSERT INTO config_info VALUES` 形式，不连接数据库。多个部署环境需要明确选择。配置占位符可用清单的 `properties` 提供非敏感值，避免将密钥写入清单。

草稿还会寻找可独立解析的 Compose 代理配置及 glTF 模型。检查前核对实际部署的代理挂载和服务清单。自动加入的项目会列入 deep 必需项。没有实际判据、命令、依赖或覆盖率阈值的能力仍保留待确认状态。

Spring 会保留可解析的映射和 Feign 常量解析结果。HTTP 优先匹配更具体的静态路由，保留上游检查失败和无法确定的请求。查看 `java-http` 结果中的 `unparsed` 和 `scope`，提取数量不代表系统接口总数。两项检查重复的上游诊断在汇总中合并，`sources` 保留来源。排版结果单独列在 `formatting`，所有检查仍按原规则判定。

## 源码归属和凭据检查

无 Git 索引的副本也会识别前端 build 入口和 build/src。Three.js 资源结合文件头、路径和文件名归类。特殊目录建议配置 `third-party` 的版本、许可证和目录摘要。核验通过后，登记源码在报告中按第三方统计，原检查仍执行。

`secrets` 对超过 `max_bytes` 的 SQL 按逻辑行分批读取，极长单行仍会增加内存占用。扫描记录区分分批文件、跳过文件和有校验证据的摘要。疑似凭据只报告位置和类型，需结合实际用途判断。

### 其他 HTTP 入口

`java-http` 会检查 Vite 中间件的固定前缀、生产环境的 Nginx 分流和网关直接返回的 Spring RouterFunction。前端仅展开输入为有限字符串字面量数组、回调直接返回请求的 map 调用。Vite 识别需要请求封装中有明确的基础路径，并能追踪中间件工厂和前缀过滤条件。生产代理识别使用 `settings.java-http.nginx` 与前端目录内的 `.env.production` 中的 `VUE_APP_BASE_API`。多个环境应分别检查。

结果中的 `alternate_routes` 记录调用点、其他入口位置以及原始 Controller 比对结果。这些记录也在 `unparsed` 中，统计时只计算一次。静态声明不能确认中间件已启用、请求头条件成立或代理目标在线，因此报告继续显示检查不完整。报告分别列出提取数量、已比较数量和其他入口待核对数量。

### 子目录测试

若包的 package.json 明确将 test 设为 `node --test`，且能找到对应的测试文件，草稿会生成带 TAP 摘要检查的测试命令。子项目使用 `cwd` 指定根目录内的测试工作目录。使用前确认依赖已按各子项目的锁文件安装。工具不会代为执行 npm 安装脚本，也不会将附带其他 shell 操作的 test 脚本转换成命令。

### Maven 快照与 Python 环境

即使项目根目录名为 `src`，工具也会把与模块 `pom.xml` 同级的 `target` 识别为 Maven 输出。索引中已跟踪的输入仍按文件保留，业务源码树里的同名包继续检查。Surefire 重写测试 XML 不应改变源码指纹。构建期间修改真实源码或规范文件仍会使快照失效。

运行 `pyright` 时可通过 `SUPERVISOR_PYRIGHT_PYTHON` 指定受信任的解释器绝对路径，适用于依赖安装在工程外的情况。以下命令使用独立环境。

```bash
SUPERVISOR_PYRIGHT_PYTHON="$HOME/envs/app/bin/python" supervisor check . --profile full
```

已有显式配置时优先保留。自动识别仅考虑根目录下唯一带有 pyvenv.cfg 的 .venv 或 venv。共享系统依赖时还要求环境与工具使用相同的基础解释器和兼容的包目录。可从结果的 `python_environment` 核对所选环境。缺失导入仍会报告。

### 内部鉴权和动态请求

启用 `require_permissions` 时，工具仍会报告缺少指定注解的接口。对方法开头直接执行或通过唯一同类私有方法调用的部分权限拒绝分支，诊断会附带 `internal_guard`。这条证据只能说明存在拒绝逻辑，实际权限范围仍需结合调用者、数据归属及业务状态验证。

HTTP 检查会跟踪 Vue methods 中简单的地址构造方法及局部请求封装的直接调用。作为方法参数传入的零参数 request 回调另记在 `callback_references`。一个封装可能对应多个调用点，因此复测时应同时比较已提取请求、实际核对数和待确认入口。

对使用相对路径或 `@/` 命名导入的请求函数，`argument_bindings` 按直接调用点记录查询对象和 FormData 字段。仅当已识别的各调用点都提供必填字段时，工具才据此完成字段名比对。Vue 初始数据只提供声明线索，不能保证运行时值有效。文件内容、类型和动态调用仍需单独验证。

在 `[settings.java-http]` 中同时设置 `nginx` 与 `compose` 后，工具可跟踪简单前缀重写、只读挂载和 Python HTTPServer 的读写分派。`alternate_routes` 会列出可定位的处理器文件和行号。容器启动条件、代理开关和连通性仍需实测。

Spring 检查可沿同包中类型明确的调用跟踪拒绝分支，并在 `client_guards` 中关联唯一匹配的 Feign 调用与服务端鉴权证据。重载歧义和动态分派会限制追踪，匹配成功也不能证明调用方身份可信。
