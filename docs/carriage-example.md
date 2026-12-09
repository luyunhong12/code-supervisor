# 车辆工程接入示例

这是 [moving_carriage_sensors](https://github.com/luyunhong12/moving_carriage_sensors) 的专用接入示例。只有运行车辆构建和仿真才需要相应的 ROS Jazzy、Gazebo 和业务依赖；其他项目可以从[配置手册](configuration.md)开始。

以下命令均在 Supervisor 仓库根目录运行。只读参数检查直接使用车辆工程自己维护的
`supervisor/parameters.toml`，避免在工具仓库重复保存会过期的路径清单。将车辆工程路径
替换为实际位置：

```bash
vehicle_root=/absolute/path/to/moving_carriage_sensors
.venv/bin/supervisor check "$vehicle_root" \
  --config "$vehicle_root/supervisor/parameters.toml" --output .generated/carriage-readonly
```

要运行构建或制动检查，先准备新副本，再在副本中运行。下面两次检查共用这个副本，依次执行：

```bash
audit_parent=$(mktemp -d)
.venv/bin/python scripts/prepare_carriage.py "$vehicle_root" "$audit_parent/audit"
workspace="$audit_parent/audit/workspace"
.venv/bin/supervisor check "$workspace" --profile full --run-commands \
  --output .generated/carriage-code
.venv/bin/supervisor check "$workspace" --config "$workspace/supervisor-brake.toml" \
  --profile deep --run-commands --output .generated/carriage-brake
```

独立制动测试通过只说明该工况通过。要接入车辆项目自己的整组物理验收，可在准备新副本时选用 `--suite baseline` 或 `--suite experimental`；具体参数见 `scripts/prepare_carriage.py --help`。这个准备脚本依赖车辆项目的目录布局，不是其他工程的安装步骤。

## Gazebo 仿真也要检查注释

仿真模型和配置同样属于审查范围。已有 `parameter-docs` 检查支持
`.sdf`、`.world`、`.urdf`、`.xacro`、XML `.launch` 及 YAML 配置，
不需要另外安装注释检查插件。ROS 的 `.launch.py` 按 Python 源码检查。

在目标工程的 `supervisor.toml` 中按真实目录合并以下配置；这里的目录只是示例，
不存在的目录应换成实际路径，不能直接覆盖工程原有检查列表：

```toml
version = 1
source = ["models", "worlds", "launch", "config"]
checks = ["python-docs", "parameter-docs"]

[settings.parameter-docs]
paths = ["models", "worlds", "launch", "config"]
```

执行 `.venv/bin/supervisor check /absolute/path/to/simulation-project`，
核对报告的 `configuration_files` 是否包含全部自有模型和世界文件。
Python 启动文件由 `source` 扫描；XML/YAML 配置由 `paths` 扫描。
第三方模型及生成文件应与自有文件分目录，检查原始 Xacro，避免手改生成的 URDF。

XML 使用紧邻元素的标准注释；每个属性在同一块注释内逐名说明。
以下只是注释格式片段，不是完整可运行模型：

```xml
<!--
    定义车体主体连杆，用于承载惯性、碰撞和可视化模型。
    name：主体连杆标识，关节引用时必须保持一致。
-->
<link name="base_link">
    <!-- 主体惯性参数；数值应来自当前建模对象的测量或计算。 -->
    <inertial>
        <!-- 质量，单位 kg；此处 12.0 仅为示例，不能作为实际车辆参数。 -->
        <mass>12.0</mass>
    </inertial>
</link>
```

注释应解释用途、单位、坐标系、取值依据及必要的范围约束。
质量、惯量、摩擦、关节限制、传感器频率/噪声、物理步长和插件参数尤其需要人工核对。
机器目前只检查 XML 可解析性、说明关联与中文存在性，不能判断数值物理合理性，
也不能发现“注释写的是 kg，实际填的是 g”这类语义错误。
完整排版规则见 [XML 标准注释](coding-standard.md#91-xml-标准注释)。

## 注释通过以后，验证实际仿真

注释通过不能替代 Gazebo 验收。审查结果应分别记录以下证据：

| 层次 | 要核对的内容 | 当前工具的边界 |
| --- | --- | --- |
| 注释与文本 | 自有模型、世界、启动及参数文件的说明与语法 | `parameter-docs` 不展开 Xacro，不验证 SDF/URDF 语义 |
| 模型加载 | 宏展开、模型资源、插件加载、关节引用及启动错误 | 需要目标工程对应版本的 ROS/Gazebo 和真实加载日志 |
| 运行行为 | 仿真时间推进、传感器数据、控制响应、复位和退出清理 | 需要真实运行场景，进程启动成功不能代替断言 |
| 物理验收 | 制动距离、稳定性、碰撞或其他项目要求 | 判据、工况和容差由项目提供，不能从实现反推“正确答案” |

已有车辆工程使用上面的副本准备与验收入口。其他工程可通过
[`acceptance` 协议](configuration.md#业务性质和性能验收)接入自己的仿真测试：
在 `checks` 中加入 `acceptance`，配置脚本、输入副本和报告路径，
并用 `[required] full = ["acceptance"]` 将其设为必需检查。
运行时使用 `--profile full --run-commands`。

验收脚本必须从本轮实际观测计算非空布尔判据；不能固定写入 `true`，
也不能用启动退出码或旧日志替代物理证据。报告应保存工况、模型版本、
运行日志与指标，随机场景还应记录种子。没有安装依赖、缺少业务判据、
超时或未运行的项目必须明确列为未完成，不能合并进“仿真通过”。
