/** @file 回环 WebSocket 传递 Python 遥测，记录前端消费结果。 */
import {execFileSync} from 'node:child_process';
import {once} from 'node:events';
import {writeFileSync} from 'node:fs';
import {WebSocket, WebSocketServer} from 'ws';

const [run_id, report] = process.argv.slice(2);
const emitted = JSON.parse(execFileSync('python3', ['src/simulate.py'], {encoding:'utf8'}));
const server = new WebSocketServer({host:'127.0.0.1', port:0});
await once(server, 'listening');
server.on('connection', socket => {
  for (const message of emitted) socket.send(JSON.stringify(message));
  socket.close();
});
const socket = new WebSocket('ws://127.0.0.1:' + server.address().port);
const received = [];
socket.on('message', raw => received.push(JSON.parse(raw.toString())));
await once(socket, 'close');
await new Promise(resolve => server.close(resolve));
writeFileSync(report, JSON.stringify({run_id, emitted, received}));
