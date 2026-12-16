# Code Supervisor · 代码督导队

Code Supervisor 是一个给 Python、C++、Java 和 JavaScript/Vue/React 工程做代码审查的命令行工具。工具装一份，每个工程用自己的 `supervisor.toml` 指定要查的代码、规则和测试。你可以直接在终端运行，拿到中文报告；整个检查过程不需要 AI 或模型密钥。

可选中文 Javadoc、Checkstyle、PMD、CPD 与 SpotBugs 检查。Java 工程默认检查 Java 8 语法、空 catch 和空 if 语句。根目录有 pom.xml 时，Java 初始化模板还会添加 Maven verify。详见 [Java 接入指南](docs/java.md) 和 [多模块示例](examples/java-demo)。
Java 进阶检查可按需接入 JUnit、JaCoCo、PIT 和 OSV 公告查询。[Spring 示例](examples/spring-demo) 演示若依权限、Mapper、Feign、Gateway 与 Vue 请求核对。[无硬件示例](examples/twin-demo) 演示 DTO、WebSocket、模型资源、浏览器视频和部署配置检查。

[24 小时稳定性测试](docs/endurance.md) · [试用与 29 项范围对照](docs/trial.md) · [检查能力](docs/capabilities.md) · [验证记录](VALIDATION.md) · [历史计划与总结](docs/history/README.md)

## 新项目首次检查

在本仓库执行 `.venv/bin/supervisor check /项目路径 --auto --deep`。已有 supervisor.toml 或指定了 --config 时使用该配置；没有项目配置时，草稿保存在本轮报告旁的 auto-supervisor.toml，不写入项目根目录。需要将报告放在工程外时加 `--output /报告目录`。

`--deep` 等同于 `--profile deep`。它不会自动授权构建或测试。先看 report.html 的范围、未执行项和建议，核实配置中的命令并补充真实测试，再用 `--config /已审阅的配置.toml --deep --run-commands` 复查。退出码 2 表示检查不完整或执行错误，1 表示有问题，0 只覆盖已执行的检查。

自动草稿会读取根 POM 的常见编译版本属性，无法确定时按 Java 8 生成。多模块版本、继承的 POM 和激活的 profile 需要人工确认。Spring 注解、DTO、Compose 等线索会触发配置建议。建议不会自动启动服务、执行 Maven 插件或发送依赖清单。

### 怎样读报告

打开报告目录下的 `report.html` 查看模块和待办。工具按最近的构建清单归组，列出没有选中源码的目录。规则状态来自整个项目，需要结合各模块的构建日志确认实际覆盖范围。自动 Java 配置在 full 和 deep 要求构建命令，缺少构建或未授权会返回 2。已有手写配置应自行审阅 required。

运行 `.venv/bin/supervisor compare 旧报告/report.json 新报告/report.json`。同项目的新格式报告会列出 module_changes，包含模块新增、移除和清单、语言数量或规则状态变化。更多示例见[数据库、DTO 样本和短时并发验收](docs/java.md#数据库与响应样本)。

## 为什么我用 Markdown

我做这个项目，是因为我自己不习惯通过 Skill 管理代码审查规则。我更习惯打开一份 Markdown：看到某条规则不适合自己的工程，就能直接改；想请另一个 AI 帮忙，也只需要让它读同一份文件。

因此，我把怎么审查、哪些地方需要人判断写进了 [AI_REVIEW.md](AI_REVIEW.md)，把可以重复执行的检查交给命令行。比如，工具能找出两段相似的代码，但它们是否表达同一条业务规则、将来是否应该一起改，仍然要结合代码判断。

## 第一次运行

以 Ubuntu 24.04 为例。默认安装并检查 Python、C++、Java 和前端工具链，需要联网。请先安装系统依赖，包括完整的 JDK。Linux x86_64 上如果缺少 Maven 或 Node.js/npm，安装脚本会下载到仓库内。其他平台请自行准备这些工具。已有 Node.js 时请确认版本满足 ^22.22.2 或 >=24.15.0。

```bash
sudo apt-get install git python3-venv cmake g++ doxygen openjdk-21-jdk curl xz-utils
```

```bash
git clone https://github.com/luyunhong12/code-supervisor.git
cd code-supervisor
bash scripts/bootstrap.sh
.venv/bin/supervisor check examples/python-demo
```

最后一条命令会按[示例配置](examples/python-demo/supervisor.toml)做快速检查。打开本次输出目录里的 **report.txt**，先看哪些项执行了，再看发现的问题。退出码 0 表示本次选定的检查通过，1 表示发现问题，2 表示执行出错或必需项未完成。需要程序读取或对比两次结果时，使用同目录下的 report.json。

查看[工程检查范围与报告说明](docs/project-review.md)，了解工具诊断、工程快照、JUnit 证据、ROS 2 检查和稳定性验收。

## 平台与依赖

**已验证平台**：Ubuntu 24.04，Node.js 24.18.0，Python 3.12，CMake 3.28，GCC/G++ 14，Doxygen 1.9。

**理论支持**：Python 3.11+（TOML 解析、类型注解）；C++ 工具链基于 CMake/CTest/GCC 通用约定，应支持其他现代 C++ 环境；前端基于 Node.js 生态，支持所有提供 ESLint、依赖等工具的 JavaScript/Vue/React 配置。

**不同平台的已知问题**：

- **macOS**：Doxygen 和 GCC/G++ 需通过 Homebrew 或 MacPorts 自行安装；尚未正式验证。
- **Windows**：CMake、GCC/G++ 可通过 MSYS2 或 WSL2 使用；不支持原生 Windows MSVC 工具链。
- **Node.js 版本**：要求 ^22.22.2 或 >=24.15.0；过旧版本的 npm/ESLint 可能有兼容性问题。工程本地 Node 版本由 package-lock.json 锁定，建议复现时用相同 Node 版本。

遇到安装或环境问题，参考 [诊断手册](docs/tool-lifecycle.md) 或运行 `supervisor doctor` 检查工具链。

## 在自己的工程里使用

在 Supervisor 仓库目录执行下面两步，将路径换成目标工程的实际路径：

```bash
.venv/bin/supervisor init /path/to/your-project
# 打开目标工程新生成的 supervisor.toml，填好源码范围、测试入口及必需检查。
.venv/bin/supervisor check /path/to/your-project --profile full --run-commands
```

日常修改可以先用默认的 quick 模式；需要测试和构建时用 full；配置了变异测试等耗时检查时再用 deep。各模式只执行配置选定的检查。使用 `--run-commands` 前请读一遍项目配置：自定义命令可以在目标工程里执行，隔离构建目录不能代替安全沙箱。

请 AI 协助时，可以直接说：

> 请先读 Code Supervisor 仓库里的 AI_REVIEW.md，再按目标工程的 supervisor.toml 运行检查。把已通过、发现问题和未执行的项目分开说明。结合源码判断哪些问题值得修，这次先不要改代码。

## 参考了谁，项目自己做了什么

- **审查原则**参考 [unclebob/ub-mode](https://github.com/unclebob/ub-mode)，整理成[24 项中文审查清单](docs/review-checklist.md)；工程约定沿用车辆项目的[通用代码规范](docs/coding-standard.md)和[结构与拆分规则](docs/architecture.md)。这份清单既供人阅读，也供 AI 使用；其中需要工程判断的条目没有被算作自动检查通过。
- **Python 质量检查**接入 unclebob 的三个项目：[crapper](https://github.com/unclebob/crapper) 结合复杂度与测试覆盖率识别风险函数，[dryer](https://github.com/unclebob/dryer) 寻找结构相似的代码，[mutator](https://github.com/unclebob/mutator) 提供变异算子，Supervisor 在副本中执行测试，观察测试能否发现改动。实际安装的上游提交见[固定版本清单](requirements-ub.txt)。
- **C++ 使用单独的工具链**：例如用 Doxygen 检查文档、Lizard 计算复杂度、jscpd 寻找重复片段、CMake/CTest 构建并运行测试。具体工具、依赖和适用范围见[能力与限制](docs/capabilities.md)。
- **Supervisor 自己负责**把规则和检测器接到同一个工程配置与命令行上，按项目指定的入口执行检查，记录检查范围、结果和日志。你可以换一个工程继续使用，也可以回头核对某个结论是怎么得出的。

## 按需阅读

| 你想做什么 | 从哪里开始 |
| --- | --- |
| 配置检查范围、函数及配置参数注释、测试与构建 | [配置手册](docs/configuration.md) · [C++ 示例](examples/cpp-demo/supervisor.toml) |
| 检查 ROS/Gazebo 仿真注释、接入真实仿真验收 | [车辆工程案例与仿真检查说明](docs/carriage-example.md) |
| 列出检查、默认模式和配置字段 | `supervisor capabilities` 或 `supervisor capabilities --json` · [能力与限制](docs/capabilities.md) |
| 核对实际验证过哪些能力 | [当前验证状态](VALIDATION.md) |
| 在 GitHub 上自动检查并保存报告 | [CI 工作流](.github/workflows/quality.yml) |

## 按语言安装

Python/C++ 使用下面的安装分组。JavaScript、Vue、React 通过工程本地 ESLint 接入，
安装与配置见 [前端检查指南](docs/frontend.md) 和 [可运行示例](examples/frontend-demo)。
前端检查使用 `--run-commands`，因为 ESLint 配置和插件属于可执行项目代码。

```bash
bash scripts/bootstrap.sh python  # Python 高级检查，不安装 C++ 工具链或 jscpd
bash scripts/bootstrap.sh cpp     # C++ 高级检查，不安装 Python 的 ub 工具
bash scripts/bootstrap.sh frontend # 前端开发工具与示例依赖
bash scripts/bootstrap.sh all      # 默认：Python、C++ 和前端
.venv/bin/supervisor doctor --language python
.venv/bin/supervisor doctor --language cpp
.venv/bin/supervisor doctor --language frontend --project examples/frontend-demo
```

Python 模式仍需 Python、venv、Git 和网络；C++ 模式另需 CMake/CTest、
GCC/G++、gcov、Doxygen、Node.js/npm。安装器不负责安装系统包。
已有环境不会因选择某模式而卸载原有工具。完整测试套件需要 all 环境。
XML 标准注释规范见 [代码规范](docs/coding-standard.md#91-xml-标准注释)。

前端注释规则见 [JavaScript 规范](docs/javascript-standard.md)：JSDoc、异步契约、Vue 组件通信与 React Hook，使用 `frontend-docs` 执行。

## 前端质量工具链

复杂度、重复、覆盖率、类型、依赖、漏洞和变异检查已接入，见 [完整质量门禁说明](docs/frontend-quality.md)。
默认值是可配置项目策略，不是框架统一标准；运行范围与上游限制须随报告一起核对。

## 前端接入与工程生命周期

0.4.0 支持 JS/Vue/React 的安装计划、框架初始化、环境诊断、前端 CI、精确诊断例外及干净发布包验证。
命令、迁移行为和例外格式见 [工具生命周期](docs/tool-lifecycle.md)。
当前实测结果以 [VALIDATION.md](VALIDATION.md) 为准，历史通过记录不代表新版本已通过所有门禁。

TypeScript/TSX、Vue 类型注释及 TOML/INI 参数说明见 [注释规范](docs/typescript-standard.md)；运行时动态依赖与业务场景断言见 [运行时契约](docs/runtime-contracts.md)。

## 许可证

Supervisor 自有代码与文档采用 [MIT 许可证](LICENSE)。中文清单参考 ub-mode，保留原作者声明；各检测器保留各自的许可证。见[第三方来源与授权](THIRD_PARTY_NOTICES.md)。

## 清理本地检查产物

在本仓库根目录执行 `.venv/bin/python scripts/clean_generated.py` 预览已出报告的旧提交门禁 mypy 缓存。加 `--objects` 可同时预览历史 C++ 检查副本中 build 目录下的目标文件和静态库。确认没有在使用这些中间件后，加 `--apply` 才会实际清理。之后如需重新链接旧副本，请重新构建。

新提交仍完整运行 mypy，不再为每次提交长期保存独立的类型缓存。检查报告、原始日志、覆盖率页面和工作区源码均保留。
