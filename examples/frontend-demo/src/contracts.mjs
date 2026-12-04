/** @file 演示异步接口和 JavaScript 对象解构的 JSDoc 契约。 */

/**
 * 根据连接名称生成本地标识。
 * @param {object} options - 调用配置。
 * @param {string} options.name - 非空名称，不修改原对象。
 * @returns {Promise<string>} 完成时得到修剪后的标识；空名称导致拒绝。
 * @throws {TypeError} 名称为空时拒绝 Promise。
 */
export async function createId({ name }) {
  if (!name.trim()) throw new TypeError('名称不能为空');
  return name.trim();
}
