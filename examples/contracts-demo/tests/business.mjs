/** @file 读取本轮库存请求，写入带场景标识和运行编号的扣减结果。 */
import { readFileSync, writeFileSync } from 'node:fs';
import { remaining } from '../src/stock.ts';
const request = JSON.parse(readFileSync(process.argv[2], 'utf8'));
writeFileSync(process.argv[3], JSON.stringify({version:1,case:request.case,run_id:request.run_id,observations:{stock:remaining(request.input.stock,request.input.amount)}}));
