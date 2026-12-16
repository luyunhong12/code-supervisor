# Java 与 Maven 工程

使用完整的 JDK 17 或 21 运行检查器。默认按 Java 8 解析 UTF-8 源码，可以保留业务工程原有的编译目标和 Maven 工具链。运行本仓库的 full 自检也需要 JDK，因为检查器自身包含 Java 源文件。JDK 由系统提供。运行 `bash scripts/bootstrap.sh java` 安装基础检查器，缺少 Maven 时自动安装仓库专用版本。

## 独立运行工具

在 Linux x86_64 上可执行 `bash scripts/install_runtimes.sh`，将 Maven 3.9.9 和 Node 26.14.0 放入本仓库 `.tools/runtimes`。也可单独传入 `maven` 或 `node`。安装时分别校验 SHA-512 和 SHA-256。已有对应压缩包时，可通过 `SUPERVISOR_MAVEN_ARCHIVE` 和 `SUPERVISOR_NODE_ARCHIVE` 提供绝对路径。CLI 优先使用这两套工具，退出后恢复 PATH。脚本不修改系统环境，也不安装 JDK。

完整安装使用 `bash scripts/bootstrap.sh all`，包括 JavaScript 解析依赖。仅执行 Java 基础检查不需要前端工具链。Maven 业务依赖仍需可用的本地缓存或仓库连接。`doctor --language java --verify` 会检查 Java、javac 和 Maven，JDK 低于 17 或无法识别版本时报告错误。

可用 `supervisor doctor --language java --project /工程路径 --verify` 按构建清单查询环境。对工程内 Wrapper 只核对存在性和执行权限，不执行脚本。Maven 专项检查仍需独立的 mvn。

## 自动构建与结果判定

新生成的配置会递归收集 Maven 与 Gradle 构建文件。full 和 deep 要求执行 Maven verify 或 Gradle build。普通子目录使用 -f 或 -p 指定目标，优先使用最近的 mvnw 或 gradlew。仅直接声明的 Maven 子模块去重，Gradle 子工程可能重复执行。没有构建入口时，请在配置中添加名为 java-build 的编译命令。已有手写配置请自行核对 required。

新生成的 Gradle 命令使用 `--project-cache-dir` 和独立参数 `{gradle_cache}` 将构建缓存放入本轮报告目录，避免项目中的 Gradle 锁文件变化触发快照错误。旧配置需要手动补上这两个参数或重新生成草稿。源码、构建文件和依赖锁仍按原规则比对。

先检查报告中的自动配置与 Wrapper，再对可信工程使用 `--run-commands`。构建在目标目录运行，可能下载依赖和写入构建产物。没有授权、缺少工具或构建失败时返回 2，日志在报告目录。构建命令成功不证明每个源文件都参与编译，也不证明运行了测试。quick 仅作静态初筛。

## 快速接入

在 Code Supervisor 仓库中执行以下命令，将路径替换成业务工程根目录。

```bash
.venv/bin/supervisor doctor --language java --verify
.venv/bin/supervisor init /path/to/auto-shiploader --language java
.venv/bin/supervisor check /path/to/auto-shiploader
.venv/bin/supervisor check /path/to/auto-shiploader --profile full --run-commands
```

环境诊断探测 java、javac、mvn 和版本。仅运行 quick 无需 Maven。初始化不会覆盖已有配置。已有配置可参考 [示例](../examples/java-demo/supervisor.toml)，将 java-static 加入 checks 及各模式必需项，合并设置和 Maven 命令。包含 Vue、Python 等多种语言的工程可用 init --detect 生成混合草稿，需另行确认前端依赖和补充 tests 命令。

## 检查范围

- java-static 使用 JDK 的 JavacTask.parse 读取扫描范围内的 .java 文件。遵循 source、exclude 和已有的生成目录规则，包括跳过 target。无需下载业务依赖，不运行项目代码或注解处理器。
- JAVA-SYNTAX 报告解析阶段的编译器错误。JAVA-EMPTY-CATCH 报告无语句的 catch 块，包括仅有注释的块。JAVA-EMPTY-IF 报告形如 `if (ready);` 的空语句。
- 在 [settings.java-static] 下设置整数 release 选择语法版本，例如 8、11 或 17，需当前 JDK 支持。files 可指定扫描范围内非空的相对路径列表。timeout 以秒计，默认 120。
- 语法检查不验证依赖、类型、Java 8 API 兼容性或 Spring 注解语义。parameter-docs 不检查 Java。若依、Feign、MyBatis 和前后端契约需另外配置下文的 java-spring 和 java-http。

## Maven 验证

初始化时发现根 pom.xml 会把 `mvn -B -ntp verify` 列为 full 和 deep 必需命令。执行前请审阅项目插件、测试及配置，命令在业务项目根目录运行，会下载依赖并写入构建产物。多模块范围由 Maven 聚合 POM 和激活的 profile 决定，独立于静态扫描范围。没有根 POM 的项目只生成静态检查，可自行加入构建命令。

Maven 非零退出、超时、缺失工具或未授权的必需命令均不能通过。Maven 成功仅证明该构建命令成功，不能保证有测试执行。核对报告目录下的 maven-verify.log 和模块的 Surefire 报告以确认测试数。运行示例可用以下命令。

```bash
.venv/bin/supervisor check examples/java-demo --profile full --run-commands
```

## 中文 Javadoc

在 `[settings.java-static]` 中设置 `javadoc = true`。默认关闭，示例已启用。检查器通过 JDK DocTrees 读取公开及受保护的方法和构造器，包括接口的隐式公开方法。方法说明、每个值参数的 `@param`、非 void 返回值的 `@return` 和声明异常的 `@throws` 或 `@exception` 都需要含有汉字的说明。只检查当前声明的直接文本，不解析继承文档、类型参数或说明的业务含义。

## Maven 生产代码质量

`java-quality` 在 full 及更高模式下运行，需要 `--run-commands` 和可信的项目代码。使用新副本编译生产代码，按模块读取以下报告。

| 工具 | 示例规则 | 报告 |
|---|---|---|
| Checkstyle | 命名、未使用的导入、花括号、equals 与 hashCode | checkstyle-result.xml |
| PMD | 圈复杂度、认知复杂度、空 catch、finally 中返回 | pmd.xml |
| CPD | 模块内至少 100 个词法单元的重复片段 | cpd.xml |
| SpotBugs | 字节码缺陷，例如确定为空的解引用 | spotbugsXml.xml |

接入已有工程时按以下步骤操作。

1. 将 [Checkstyle 规则](../examples/java-demo/supervisor-checkstyle.xml) 和 [PMD 规则](../examples/java-demo/supervisor-pmd.xml) 放入 Maven 根目录，保留文件名。合并 [父 POM](../examples/java-demo/pom.xml) 的 PMD 插件配置，让每个生产模块继承规则。聚合但不继承的模块需单独配置。
2. 参考 [示例配置](../examples/java-demo/supervisor.toml) 添加 checks、policy、required 和 settings。将 inputs 中的 core 换成实际模块目录，列出所有父 POM、规则及构建所需文件。请勿将密钥或无关的业务数据放入副本。副本保存在本轮报告的 java-quality/workspace 目录中。
3. 从聚合根目录运行 full。首次使用需要联网下载 Maven 插件及依赖。检查器会在副本中另行执行 compile 和分析目标，耗时上限默认 900 秒。maven-verify 仍在原工程单独执行。

当前支持标准 src/main/java、target 目录和示例使用的插件报告布局。测试源码由 java-static 和 Maven 测试覆盖。Checkstyle、CPD 逐文件核对扫描集合，PMD 报告仅列出违规，SpotBugs 核对类数量和缺陷统计，不证明所有源码均有对应字节码。生成源码、非标准源码布局或自定义报告位置可能导致范围不匹配。工具出错、缺报告、规则副本不一致或 SpotBugs 报告缺失类都会使检查无法通过。报告中的工具原始说明可能是英文。

## 测试和变异门禁

在 [示例配置](../examples/java-demo/supervisor.toml) 中，java-coverage 和 java-mutation 都需要显式的 inputs、可信工程和 --run-commands。两者在独立副本中运行，默认每个生产模块最低百分比 minimum 为 80，示例为 100。按业务模块评估阈值。请把所有构建输入及测试列入 inputs。

- full 的 java-coverage 执行 Maven Enforcer 依赖收敛检查、Surefire 单元测试和 JaCoCo。每个生产模块必须实际执行测试。跳过、空套件、漏报源文件、逐行明细与总数不符都不能通过。默认路径为 target/surefire-reports 和 target/site/jacoco/jacoco.xml。只统计行覆盖率，不包含 Failsafe 集成测试。没有字节码的接口可能不出现在报告中，缺失的源码会阻止通过。
- deep 额外运行 java-mutation，通过 PIT 的 XML 与运行汇总交叉验证杀死率。仅 KILLED 计为被杀死，未覆盖变异留在分母内，超时和运行异常判为执行错误。测试依赖 JUnit 4，使用 JUnit 5 的项目需要提供相应 PIT 插件。范围为 PIT 实际产生的变异，不能证明每行都可变异。
- 运行完整 Java 示例可执行 `.venv/bin/supervisor check examples/java-demo --profile deep --run-commands --strict-scope`。

## 公开 Maven 依赖公告查询

独立的 [advisories.toml](../examples/java-demo/advisories.toml) 可按需启用 java-vulnerabilities，在 deep 下通过 Maven dependency:tree 解析标准生产模块中的直接、传递和测试依赖。执行前需确认 public_groups 逐一列出了可对外公开的 groupId。检查器会向 api.osv.dev 发送对应 groupId、artifactId 和版本号，不上传源码。Maven 自身仍按项目配置访问仓库。任何分组未经授权时，检查器会在发起 OSV 查询前中止整批检查。

```bash
.venv/bin/supervisor check examples/java-demo --config examples/java-demo/advisories.toml --profile deep --run-commands
```

结果只反映查询时 OSV 对具体包版本返回的公告。命中公告会阻止通过，不能据此判断运行时是否受影响。网络异常、服务返回缺失或分页未读完均为执行错误。没有依赖或含内部依赖的项目不应把此检查当作完整的安全验收。

## Spring Cloud 与若依静态声明

运行 `.venv/bin/supervisor check examples/spring-demo --profile full --run-commands --strict-scope` 可验证 [跨文件示例](../examples/spring-demo)。示例是供 JDK 解析的声明片段，无需启动 Spring 或连接 Nacos。按 services.json 登记服务目录、应用 YAML、网关 YAML 和 Mapper XML，并将这些配置文件加入 policy。java-spring 使用 JDK 解析 Java 注解和接口，不加载项目代码。

- 读取嵌套 YAML 中的 spring.application.name，核对显式 Nacos 注册名、Gateway 的 lb:// 目标以及服务目录归属。别名需要人工核实。示例只支持单文档配置和已登记服务的负载均衡路由。
- Controller 与 Feign 按服务、HTTP 方法和完整字面量路径匹配，比较显式 PathVariable 和 RequestParam 名称及源码类型。仅处理顶层声明、单路径和明确 HTTP 方法。动态常量、多个路径或语法错误可能导致执行错误。未核对继承、请求体、返回类型、可选参数语义和运行时路由。
- require_permissions 默认为 false。启用后检查端点方法或类上是否出现 RequiresPermissions 或 InnerAuth。非公开或静态事务方法会提示代理风险。检查不证明权限和事务实际生效。
- 以 Mapper 结尾或带 Mapper 注解的接口中，未直接标注增删改查或 Provider 的抽象方法需要唯一的 namespace 和语句 id。框架注入方法和多数据库同名语句需人工核实。

## Vue、Axios 与 Gateway

[示例](../examples/spring-demo) 的 java-http 读取 frontend 目录中已扫描的脚本。需要允许执行命令，优先使用检查器安装目录的 typescript 和 @vue/compiler-sfc，缺少依赖时再从受信任的项目解析。它会先核对 java-spring 的服务声明。

支持 axios 或 request 的对象调用和 get、post、put、delete、patch 方法。仅处理静态网关相对路径，拼接的变量和模板插值按单个路径段处理。按 lb://、单个 `Path=/前缀/**` 及可选 StripPrefix 路由匹配，检查 HTTP 方法、路径和显式必填 RequestParam 名称。无法解析的动态请求对象、复杂路由、无已识别调用等情况不会通过。未识别的包装函数、别名、运行时拦截器、请求体及响应字段均不在此规则范围内。

## Python 仿真、WebSocket 与 Java DTO

[无硬件示例](../examples/twin-demo) 通过 Node.js 在本机回环地址和随机端口传输 Python 生成的两帧遥测。java-messages 使用 JDK 读取 DTO，逐帧比对字段名、类型、顺序和收发值。它不连接设备或实际业务服务。

```bash
npm ci --prefix examples/twin-demo --ignore-scripts
.venv/bin/supervisor check examples/twin-demo --profile full --run-commands --strict-scope
```

适配自己的工程时，在 dto 指定一个无继承的 Java 类，inputs 包含所选源码、运行程序和必要依赖。检查器会在独立副本中运行 argv，替换独立参数 {run_id} 和 {report}。可信运行程序须写入包含 run_id、emitted、received 的本轮 JSON 文件。两端均为非空有序消息数组。报告含原始遥测，请使用脱敏场景。

当前按扁平、非空、字段集严格相同的 JSON 对象检查。支持 String、boolean、int、long、float、double 和对应包装类型。长整数按 JavaScript 安全整数范围核对。静态及 transient 字段不参与检查，不支持嵌套对象、继承及自定义序列化。本检查不证明实际 Jackson 序列化行为或现场链路可靠性。

## 数字孪生模型和浏览器回归

示例的 twin-assets 用 paths 明确列出要核对的 glTF 2 或 GLB 文件。它检查 LFS 指针、GLB 头和块长度、相对路径或 base64 资源、缓冲区视图和图片引用。不会访问远程资源，也不验证全部 glTF 规范或还原模型外观。把模型与引用资源加入 policy 可记录其指纹。

安装示例的锁定依赖后，使用 Chrome 和 Node.js 24 运行浏览器场景。默认 Chrome 路径为 /usr/bin/google-chrome，可以通过 CHROME_BIN 指定其他安装位置。

```bash
.venv/bin/supervisor check examples/twin-demo --profile deep --run-commands --strict-scope
```

[浏览器运行程序](../examples/twin-demo/src/browser.mjs) 通过 Puppeteer 在受控页面中加载本地 Three.js 和小型 glTF 测试模型，重复创建、渲染并释放几何体与纹理。画布视频通过本机 WebRTC 对等连接发送，并核对解码宽度、轨道结束及连接关闭状态。business-contracts 按 [场景断言](../examples/twin-demo/browser.json) 独立判定结果。慢帧时间包含浏览器调度等待，示例阈值只用于发现长时间卡顿。计数器归零无法证明 GPU 或进程没有内存泄漏。

场景允许 Chrome 软件渲染，仅用于随附的可信本地示例。尚未加载实际 LoaderThreeDModel 组件、视频服务器或摄像头。接入业务项目时要替换运行程序和断言，并保留本轮运行标识。

## Docker Compose 和 Nginx 声明

compose-links 读取单个 Compose 文件和一份 Nginx 代理配置。设置中的 proxy 指定运行 Nginx 的服务名。[部署片段](../examples/twin-demo/deploy) 使用占位镜像，仅用于检查声明，不能直接部署。

检查器核对 depends_on 服务、循环依赖、service_healthy 所需的显式健康测试，以及 proxy_pass 指向的服务、共享网络和容器 TCP 端口。示例中 18080:8080 的 18080 是主机端口，容器间调用应使用 gateway:8080。此规则要求 ports 或 expose 明确列出目标端口，属于可选项目规范。镜像自带的健康检查和未列出的监听端口需要人工核对。

仅支持静态直接代理，不展开 include、upstream、环境变量或多个 Compose 文件。检查不会拉取镜像、启动容器、解析真实 DNS 或探测服务可用性。

## 分支与路径参数

java-coverage 同时核对 JaCoCo 逐行分支数和模块汇总。没有分支时百分比显示未知，minimum 仍是行覆盖率门槛。java-http 对静态十进制 int 和 long 路径变量检查格式和范围，动态段和百分号编码需复核。请求 URL 的片段不会计入查询参数，额外识别 axios.head 和 axios.options。

## 数据库与响应样本

在项目配置的 checks 和对应模式的 required 中加入 `java-schema`，再按项目路径补充以下设置。仅对可信项目授权 `--run-commands`。

```toml
[settings.java-schema]
migrations = ["db/001.sql", "db/002.sql"]
table = "device"
dto = "src/main/java/demo/DeviceDTO.java"
columns = { deviceId = "id" }
response = "fixtures/device.json"
release = 17
```

按列表顺序在空 SQLite 内存库重放兼容的 CREATE TABLE、CREATE INDEX 和 ALTER TABLE。单文件最多一百万字符，拒绝 DML 和查询。按 DTO 字段名或显式映射核对列名和常用标量类型族，允许表中有其他列。可选的扁平 JSON 样本要求字段集合及值类型与 DTO 一致。请另外验证生产数据库方言、空值、精度、ORM 映射和在线响应。

## 短时并发验收

适用于任何语言。将 `load-test` 加入 checks 和 required.deep，在可信项目执行 deep 并加 `--run-commands`。替换为真实的本地验收程序，程序应验证业务结果，成功返回 0，断言失败返回 1，其他退出码视为执行异常。

```toml
[settings.load-test]
inputs = ["tests", "src"]
argv = ["{python}", "tests/scenario.py", "{worker}", "{sample}"]
workers = 2
runs = 10
timeout = 30
p95_ms = 2000
```

1 至 8 个独立副本，总样本数介于副本数和 100 之间。每个副本串行复用，工作编号与样本编号从 0 开始。timeout 是单个命令的秒数。load-test/samples.json 记录命令耗时和整体吞吐量，包含进程启动开销。外部资源不会隔离，请使用专用测试数据。小样本的 P95 可能等于最大值，不能据此推算长期容量。
