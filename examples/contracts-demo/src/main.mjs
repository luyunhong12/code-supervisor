/** @file 执行动态库存模块。 */
const name = process.argv[2];
const stock = await import(`./${name}.ts`);
if (stock.remaining(3, 1) !== 2) throw new Error("库存异常");
