# 项目试用与检查边界

在本仓库根目录运行。库存示例需要已安装的检查器和 JDK 17 或 21。不会启动长期测试。

```bash
.venv/bin/supervisor check examples/stock-demo --deep --run-commands --strict-scope
```

示例在独立内存数据库中扣减库存、重放重复订单、检查回滚，再验证下一笔交易。两个工作副本合计执行六次短命令。打开本轮报告目录中的 report.html 查看模块和未完成项。load-test/samples.json 记录每次执行结果。若把示例副本 response.json 的 quantity 改成 amount，字段核对、业务验收和并发验收都应报错。

## 检查自己的工程

先使用真实绝对路径替换以下 project 变量。第二条命令用于 Java 工程，查看构建工具是否可用。

```bash
project=/你的工程目录
.venv/bin/supervisor doctor --language java --project "$project" --verify
.venv/bin/supervisor check "$project" --auto --deep --strict-scope --output "$HOME/supervisor-reports"
```

未授权命令时，首次返回 2 很常见。阅读报告并确认构建清单、源码、测试命令与未执行项。已有配置时优先使用现有配置。新草稿保存在报告旁，可复制到自己的配置目录修改。工具无法推断业务验收标准。对可信项目，确认命令和 Wrapper 后可执行以下复查。

```bash
.venv/bin/supervisor check "$project" --config /已审阅的配置.toml --deep --strict-scope --run-commands --output "$HOME/supervisor-reports"
```

编译和测试可能修改目标工程、使用网络或访问外部服务。副本不提供系统级隔离。退出码 0 表示本轮选中的检查通过，1 表示发现问题，2 表示检查不完整或执行错误。严格范围不会自动启用所有候选规则。

## 可选 npm 锁文件核对

在 checks 中加入 npm-lock，并按项目选择需要检查的模块目录。

```toml
[settings.npm-lock]
paths = ["ui", "admin"]
```

支持 npm v2/v3 注册表依赖。目录中须同时有 package.json 和 package-lock.json。根清单对比包含直接依赖、开发依赖、可选依赖和 peer 声明。精确三段版本再对照安装条目，版本范围只比较声明。本地链接、内嵌包、非 HTTP(S) 来源需另行审查。摘要只核对 SHA-2 格式，包内容和上游公告应独立验证。

## 本轮范围对照

编号沿用试用前的改进清单。第 21 项由使用者另行安排。

| 编号 | 当前可用能力 | 仍要核实的部分 |
|---|---|---|
| 1、2 | 新生成的 Java 配置要求构建，缺失入口或授权会阻断 full 和 deep | 手写配置、跳过编译的构建脚本和未纳入源码 |
| 3、5 | 递归识别构建文件、生成 Java 命令、按目录列出待办 | 非标准目录、混合工程的业务测试命令 |
| 4 | 已知错误、正确样本、未授权及工具缺失回归 | 真实项目误报率和漏报率不能从示例估算 |
| 6、7 | 按工程预检 Maven、Gradle 和 Wrapper，支持独立子工程 | 多 JDK、动态 profile、真实 Gradle 构建及空任务 |
| 8、12、15 | Spring 网关方法、字面量整型路径、请求片段处理、JSON 样本 | 动态路由、嵌套响应、浏览器真实交互 |
| 9 | Python 协程中的常见直接阻塞调用 | 别名、动态派发和真实调度 |
| 10、11 | C++ 和 Python 回调等待、ROS 字段上限、既有插桩入口 | TSan 环境兼容、现场实时负载与长期泄漏 |
| 13、16 | Java DTO、SQLite 兼容迁移、字段类型族核对 | 生产方言、精度、可空性、实际 ORM 映射 |
| 14、18 | Compose 依赖条件、健康指令、Nginx 静态代理及配置契约 | 多配置合并、运行时环境变量、真实部署 |
| 17、19、20 | Java、Python、SQL、JSON 共用验收样本，库存重复提交和回滚重试 | 目标工程的跨服务事务、故障事件和业务断言 |
| 22、23 | 有界并发验收，记录 P95、吞吐量和失败样本 | 专用环境、代表性负载、服务内部性能定位 |
| 24 | JaCoCo 逐行分支与汇总核对，提供缺失分支位置 | 未覆盖路径仍需业务补测 |
| 25 | npm 清单和锁文件、摘要格式离线核对 | 下载内容、供应商可信性、在线依赖审查 |
| 26、27 | 报告模块拆分、DTO 解析复用、单次快照复用哈希、短命令并发 | 全局任务并发调度、跨轮缓存失效验证 |
| 28、29 | 离线 HTML 模块待办、compare 新增移除及变化目录 | 长期趋势、完整调用图和多项目界面 |
| 30 | 增加三平台基础安装和 Java quick 工作流 | Windows 和 macOS 的远端结果及完整工具链支持 |
