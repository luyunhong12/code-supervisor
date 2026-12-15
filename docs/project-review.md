# 核对一次工程检查的范围

在 Code Supervisor 仓库运行以下命令。把路径改成目标工程，执行自定义命令之前先审阅目标配置。

```bash
.venv/bin/supervisor doctor --verify
.venv/bin/supervisor check ../my_project --profile full --run-commands
```

默认的 doctor 只检查可发现性。Python 和 C++ 的 `--verify` 还会执行外部程序的版本查询，因此只应使用可信 PATH。Python 包显示安装版本。工具搜索顺序为当前解释器目录、仓库 .tools、PATH。PATH 中常见的外部虚拟环境路径会有警告。安装和更新仍通过 `bash scripts/bootstrap.sh` 完成。运行依赖系统提供的 venv、编译器和 Node 等基础工具。

## 读报告

先看 report.html 或 report.txt 的范围摘要，再查 report.json。

- `completeness.states` 列出各项状态。候选项根据识别到的语言和包清单推断。通用检查还需确认项目是否有对应输入。配置过的检查以本次结果为准。
- `completed` 只统计得到通过或失败结论的检查。错误、工具缺失、未执行、未配置和不适用均单列。`manual_review` 保留需要人工确认的参数位置。
- `files` 是源码选择器选中的文件。各检查器可能继续缩小范围。`inventory.outside_source` 列出扫描根之外的已识别源码，可能包含第三方代码或示例。
- `inventory.excluded` 列出跳过的路径，包括符号链接和整个生成目录。工具不进入这些目录逐文件计数。`unclassified` 列出无法按已知类型分类的文件。
- `inventory.input_hashes` 记录源码、常见配置、构建文件和接口的 SHA-256。显式 exclude 过滤的源码仍可参与快照。检查前后有增删或内容变化时，`changed_inputs` 给出路径，门禁返回 2。两次快照无法发现中途改动后原样恢复的情况。

默认不因候选能力缺少配置而阻断。需要某项检查时在 `[required]` 中按模式列出。额外选项 `--strict-scope` 会在存在范围外源码或配置项未执行时返回 2，包括当前模式没有选择的项目。它不会把所有候选项强制设为必需项。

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
```

包检查核对包名、无条件构建依赖环、ament_cmake 的 project 名、字面量接口登记和分段。宏和动态列表需要构建验证。packages.json 记录包版本、声明的许可证和依赖，不能据此判断许可证兼容性。

参数检查一次绑定一个节点的扁平 YAML 和一个 Python 或 C++ 文件。可以指定参数包装函数名。重复 YAML 键、动态参数名或无法解析的源码会导致证据不完整。未覆盖的声明允许使用默认值，不能推断类型的调用会列入人工复核。此检查不推断 launch 参数覆盖或设备约束。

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
- 不设置 `colcon_packages` 的检查沿用原有单个 CMake 入口。`cpp-mutation` 仍使用单个入口。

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
