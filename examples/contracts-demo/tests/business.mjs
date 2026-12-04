import { readFileSync, writeFileSync } from 'node:fs';
import { remaining } from '../src/stock.ts';
const request = JSON.parse(readFileSync(process.argv[2], 'utf8'));
writeFileSync(process.argv[3], JSON.stringify({version:1,case:request.case,run_id:request.run_id,observations:{stock:remaining(request.input.stock,request.input.amount)}}));
