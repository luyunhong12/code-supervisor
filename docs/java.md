# Java 与 Maven 工程

使用完整的 JDK 17 或 21 运行检查器。默认按 Java 8 解析 UTF-8 源码，可以保留业务工程原有的编译目标和 Maven 工具链。运行本仓库的 full 自检也需要 JDK，因为检查器自身包含 Java 源文件。Python 安装脚本不安装 JDK 或 Maven。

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
- 语法检查不验证依赖、类型、Java 8 API 兼容性或 Spring 注解语义。parameter-docs 不检查 Java。尚未提供若依、Feign、MyBatis 和前后端接口契约专项规则。

## Maven 验证

初始化时发现根 pom.xml 会把 `mvn -B -ntp verify` 列为 full 和 deep 必需命令。执行前请审阅项目插件、测试及配置，命令在业务项目根目录运行，会下载依赖并写入构建产物。多模块范围由 Maven 聚合 POM 和激活的 profile 决定，独立于静态扫描范围。没有根 POM 的项目只生成静态检查，可自行加入构建命令。

Maven 非零退出、超时、缺失工具或未授权的必需命令均不能通过。Maven 成功仅证明该构建命令成功，不能保证有测试执行。核对报告目录下的 maven-verify.log 和模块的 Surefire 报告以确认测试数。运行示例可用以下命令。

```bash
.venv/bin/supervisor check examples/java-demo --profile full --run-commands
```
