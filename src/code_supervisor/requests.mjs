/** @file 提取前端脚本中的静态 HTTP 调用，不执行被检查的业务源码。 */
import {readFileSync, writeFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';

const [base, manifest, output] = process.argv.slice(2);
const projectRequire = createRequire(resolve(base, 'package.json'));
const supervisorRequire = createRequire(import.meta.url);

/**
 * 优先从检查器加载解析依赖，独立安装时再查找项目依赖。
 * @param {string} name - 解析器包名。
 * @returns {object} 解析器模块。
 */
function require(name) {
  try {
    supervisorRequire.resolve(name);
  } catch (error) {
    if (error.code !== 'MODULE_NOT_FOUND') throw error;
    return projectRequire(name);
  }
  return supervisorRequire(name);
}
const ts = require('typescript');

/**
 * 字符串拼接中的单个变量视作一个动态路径段。
 * @param {object} node - 路径表达式。
 * @returns {string} 静态路径及动态占位符。
 */
function url(node) {
  if (ts.isStringLiteralLike(node)) return node.text;
  if (ts.isTemplateExpression(node)) {
    return node.head.text + node.templateSpans.map(span => '{}' + span.literal.text).join('');
  }
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    return url(node.left) + url(node.right);
  }
  if (ts.isIdentifier(node) || ts.isPropertyAccessExpression(node)) return '{}';
  throw Error('不能确定 HTTP 地址');
}

/**
 * 读取不含展开和动态键的请求参数。
 * @param {object} node - 请求对象。
 * @returns {Map} 属性表达式索引。
 */
function object(node) {
  if (!node) return new Map();
  if (!ts.isObjectLiteralExpression(node)) throw Error('动态请求对象需要人工核对');
  const values = new Map();
  for (const prop of node.properties) {
    if (!prop.name?.text || values.has(prop.name.text)) throw Error('请求对象含重复或动态属性');
    values.set(prop.name.text, prop.initializer ?? prop.name);
  }
  return values;
}

/**
 * 提取一个 Vue 组件或独立脚本中的请求。
 * @param {string} file - 工程内文件路径。
 * @returns {object} 文件名及调用列表。
 */
function inspect(file) {
  let code = readFileSync(file, 'utf8');
  if (file.endsWith('.vue')) {
    const {descriptor, errors} = require('@vue/compiler-sfc').parse(code, {filename:file, pad:'space'});
    if (errors.length) throw Error(String(errors[0]));
    if (descriptor.script?.src || descriptor.scriptSetup?.src) throw Error('外部脚本需要单独核对');
    code = [descriptor.script, descriptor.scriptSetup].filter(Boolean).map(b => b.content).join('\n');
  }
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, true, file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  if (source.parseDiagnostics.length) throw Error(file + ' 脚本解析失败');
  const calls = [];
  /**
   * 识别 Axios 和若依 request 包装调用。
   * @param {object} node - TypeScript 语法节点。
   */
  function visit(node) {
    if (ts.isCallExpression(node)) {
      const callee = node.expression.getText(source);
      const match = /^(axios|request)(?:\.(get|post|delete|put|patch|head|options|request))?$/.exec(callee);
      if (match) {
        const verb = match[2] === 'request' ? undefined : match[2];
        const config = object(node.arguments[verb ? (['post','put','patch'].includes(verb) ? 2 : 1) : 0]);
        const method = config.get('method');
        if (method && !ts.isStringLiteralLike(method)) throw Error('动态 HTTP 方法');
        const path = url(verb ? node.arguments[0] : config.get('url'));
        if (!path.startsWith('/') || path.startsWith('//') || config.has('baseURL')) throw Error('需要明确的网关相对路径');
        const address = path.split('#', 1)[0];
        const separator = address.indexOf('?');
        const target = separator < 0 ? address : address.slice(0, separator);
        const query = separator < 0 ? '' : address.slice(separator + 1);
        const params = [...object(config.get('params')).keys(), ...new URLSearchParams(query).keys()];
        calls.push({line:source.getLineAndCharacterOfPosition(node.getStart()).line+1, path:target,
          verb:(verb ?? method?.text ?? 'get').toUpperCase(), params});
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  return {file,calls};
}

const files = JSON.parse(readFileSync(manifest, 'utf8'));
writeFileSync(output, JSON.stringify(files.map(inspect)));
