# TypeScript 与配置注释

0.4.0 使用 TypeScript 编译器 AST 解析 `.ts/.tsx/.mts/.cts`，Vue SFC 使用 compiler-sfc 分离脚本后检查。原生类型不要求重复写 JSDoc `{type}`；注释说明用途、约束及返回含义。

文件需要中文 `@file`/`@fileoverview`/`@module` 文档；函数、类型、接口、类、成员、枚举、命名空间与具名元组成员需要中文说明。函数参数按名称对应 `@param`，泛型使用 `@typeParam` 或 `@template`；返回值、抛出异常与生成器分别说明 `@returns`、`@throws`、`@yields`。解构参数需要根参数及字段说明。React TSX、memo/forwardRef 的回调按函数规则检查。

Vue `defineProps`/`defineEmits` 检查本地类型成员或运行时声明；无法展开的外部类型与动态表达式会报告无法完整检查，需要显式本地契约。它不替代 `js-types` 的编译器类型校验。

```typescript
/** @file 库存计算。 */
/** 计算可用库存。
 * @param stock 当前库存。
 * @param amount 本次扣减数量。
 * @returns 扣减后的库存。
 */
export function remaining(stock: number, amount: number): number {
  return stock - amount;
}
```

`frontend-docs` 执行完整前端注释检查；`parameter-docs` 只检查参数说明。初始化使用 `supervisor init --language typescript`，安装使用 `supervisor setup --language typescript`；Vue/React 工程仍选择对应框架。

TOML 按 TOML 1.0 严格语法解析；INI 按 ConfigParser 严格语法解析，禁用插值。声明前连续中文注释或行尾中文注释关联当前项，空行终止关联。显式表、数组表、节及每个键单独检查。INI 键大小写不敏感，DEFAULT 仅记录声明一次。多行值不是新参数。TOML 引号键与点分键保持不同路径。行内表成员不能沿用容器说明，可用既有 `documentation` 配置关联 Markdown 参数表。

参数路径使用 JSON Pointer：`/section/key`；键中的 `~` 和 `/` 分别转义为 `~0` 和 `~1`；数组表按索引定位，例如 `/items/0/name`。不合法语法、重复键、无法解析结构均不能通过。
