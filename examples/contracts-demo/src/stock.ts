/** @file 库存规则。 */
/** 根据合法请求扣减库存。
 * @param stock 原始库存。
 * @param amount 扣减数量。
 * @returns 结果库存，拒绝非法或超量请求。
 */
export function remaining(stock: number, amount: number): number {
  return amount < 0 || amount > stock ? stock : stock - amount;
}
