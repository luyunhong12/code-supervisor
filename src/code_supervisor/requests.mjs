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
const files = JSON.parse(readFileSync(manifest, 'utf8'));
const sources = new Map();
const records = [];

// TypeScript 只能读取清单内已解析的脚本，禁止加载项目插件、声明包和配置文件。
for (const file of files) {
  const row = {file, calls: [], unparsed: []};
  records.push(row);
  let code = readFileSync(file, 'utf8');
  if (file.endsWith('.vue')) {
    const {descriptor, errors} = require('@vue/compiler-sfc').parse(code, {filename:file});
    if (errors.length || descriptor.script?.src || descriptor.scriptSetup?.src) {
      row.unparsed.push({line:1, reason:'Vue 语法错误或外部脚本'});
      continue;
    }
    const blocks = [descriptor.script, descriptor.scriptSetup].filter(Boolean)
      .sort((a, b) => a.loc.start.offset - b.loc.start.offset);
    let offset = 0;
    code = blocks.map(block => {
      const pad = code.slice(offset, block.loc.start.offset).replace(/[^\n]/g, ' ');
      offset = block.loc.end.offset;
      return pad + block.content;
    }).join(';');
  }
  const name = resolve(file);
  let source = ts.createSourceFile(name, code, ts.ScriptTarget.Latest, true,
    file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  if (source.parseDiagnostics.length && /\.(?:[cm]?js|vue)$/.test(file)) {
    source = ts.createSourceFile(name, code, ts.ScriptTarget.Latest, true, ts.ScriptKind.JSX);
  }
  if (source.parseDiagnostics.length) {
    const line = source.getLineAndCharacterOfPosition(source.parseDiagnostics[0].start ?? 0).line + 1;
    row.unparsed.push({line, reason:'脚本解析失败'});
  } else {
    sources.set(name, source);
  }
}
const program = ts.createProgram([...sources.keys()], {
  allowJs:true, allowNonTsExtensions:true, noLib:true, types:[],
  moduleResolution:ts.ModuleResolutionKind.Node10,
  moduleDetection:ts.ModuleDetectionKind.Force,
  target:ts.ScriptTarget.Latest,
}, {
  /**
   * 读取清单内已解析的语法树。
   * @param {string} name - 待解析的脚本路径。
   * @returns {object|undefined} 分析用脚本。
   */
  getSourceFile: name => sources.get(resolve(name)),
  /**
   * 禁用默认标准库。
   * @returns {string} 空库路径。
   */
  getDefaultLibFileName: () => '',
  /**
   * 以调用进程的项目目录解析模块。
   * @returns {string} 工程根目录。
   */
  getCurrentDirectory: () => process.cwd(),
  /**
   * 保留脚本路径原始大小写。
   * @param {string} name - 待解析的脚本路径。
   * @returns {string} 原始路径。
   */
  getCanonicalFileName: name => name,
  /**
   * 严格区分模块路径大小写。
   * @returns {boolean} 是否区分大小写。
   */
  useCaseSensitiveFileNames: () => true,
  /**
   * 使用统一的换行符。
   * @returns {string} 换行符。
   */
  getNewLine: () => '\n',
  /**
   * 限制导入解析到清单内文件。
   * @param {string} name - 待解析的脚本路径。
   * @returns {boolean} 文件是否在清单内。
   */
  fileExists: name => sources.has(resolve(name)),
  /**
   * 仅使用清单内已加载的源码。
   * @param {string} name - 待解析的脚本路径。
   * @returns {string|undefined} 文件文本。
   */
  readFile: name => sources.get(resolve(name))?.text,
  /**
   * 只解析语法树，不生成编译产物。
   */
  writeFile: () => {},
});
const checker = program.getTypeChecker();
/**
 * 仅跟随清单内有明确符号的函数声明。
 * @param {object} node - 调用表达式的函数名。
 * @returns {object|undefined} 对应的函数定义。
 */
function declaration(node) {
  let symbol = checker.getSymbolAtLocation(node);
  if (symbol?.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  const fn = symbol?.valueDeclaration;
  if (fn && ts.isFunctionDeclaration(fn) && fn.body) return fn;
}

/**
 * 从请求封装中提取固定前缀，未明确拼接时不推测。
 * @param {object} node - 请求函数名称。
 * @returns {string|undefined} URL 前缀。
 */
function basePrefix(node) {
  const fn = declaration(node);
  const arg = fn?.parameters[0];
  if (!arg || !ts.isIdentifier(arg.name)) return;
  for (const statement of fn.body.statements) {
    if (!ts.isVariableStatement(statement)) continue;
    for (const decl of statement.declarationList.declarations) {
      if (decl.name.getText() !== 'url') continue;
      let expr = decl.initializer;
      while (expr && ts.isBinaryExpression(expr) && expr.operatorToken.kind === ts.SyntaxKind.PlusToken) {
        if (ts.isStringLiteral(expr.left) && ts.isIdentifier(expr.right) &&
            checker.getSymbolAtLocation(expr.right) === checker.getSymbolAtLocation(arg.name)) return expr.left.text;
        expr = expr.left;
      }
    }
  }
}

/**
 * 识别 Vite 中间件直接返回的处理函数及其首条 URL 前缀过滤条件。
 * @param {object} call - 插件注册调用。
 * @returns {string|undefined} 中间件可能接管的请求前缀。
 */
function middlewarePrefix(call) {
  if (!call.expression.getText().endsWith('.middlewares.use')) return;
  const factory = call.arguments[0];
  if (!factory || !ts.isCallExpression(factory)) return;
  const fn = declaration(factory.expression);
  const handler = fn?.body.statements.find(ts.isReturnStatement)?.expression;
  if (!handler || !ts.isArrowFunction(handler) || !ts.isBlock(handler.body)) return;
  const guard = handler.body.statements[0];
  if (!guard || !ts.isIfStatement(guard) || !ts.isPrefixUnaryExpression(guard.expression) ||
      guard.expression.operator !== ts.SyntaxKind.ExclamationToken) return;
  const check = guard.expression.operand;
  const next = guard.thenStatement;
  if (!ts.isReturnStatement(next) || !next.expression || !ts.isCallExpression(next.expression) ||
      next.expression.expression.getText() !== handler.parameters[2]?.name.getText()) return;
  if (ts.isCallExpression(check) && check.expression.getText() === handler.parameters[0]?.name.getText() + '.url.startsWith' &&
      check.arguments.length === 1 && ts.isStringLiteral(check.arguments[0])) return check.arguments[0].text;
}



/**
 * 在单个调用内解析常量引用和对象展开，限制循环引用和大规模展开。
 * @param {object} call - HTTP 调用节点。
 * @param {string} verb - 快捷方法名。
 * @param {object} binding - 可选的数组回调参数与字面量。
 * @returns {object} 调用地址、请求方法及已知参数。
 */
function request(call, verb, binding) {
  let budget = 512;

  /**
   * 跟随局部常量、相对导入和静态路径表访问。
   * @param {object} node - 属性值或引用。
   * @returns {object} 静态表达式或未解析的原节点。
   */
  function value(node) {
    if (--budget < 0) throw Error('请求常量展开超过限制');
    if (!node) return;
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node)) {
      return value(node.expression);
    }
    if (ts.isIdentifier(node)) {
      let symbol = ts.isShorthandPropertyAssignment(node.parent) && node.parent.name === node
        ? checker.getShorthandAssignmentValueSymbol(node.parent) : checker.getSymbolAtLocation(node);
      if (symbol?.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
      if (binding && symbol === binding.symbol) return binding.literal;
      const decl = symbol?.valueDeclaration;
      if (decl && ts.isVariableDeclaration(decl) && ts.isIdentifier(decl.name) &&
          (decl.parent.flags & ts.NodeFlags.Const)) return value(decl.initializer);
    }
    if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) {
      const key = node.name?.text ?? literal(node.argumentExpression);
      if (key !== undefined) {
        const prop = object(node.expression).fields.get(key);
        if (prop) return value(prop);
      }
    }
    return node;
  }

  /**
   * 只接受已知字符串和数字字面量。
   * @param {object} node - 表达式。
   * @returns {string|undefined} 字面量文本。
   */
  function literal(node) {
    const item = value(node);
    if (item && (ts.isStringLiteralLike(item) || ts.isNumericLiteral(item))) return item.text;
  }

  /**
   * 识别有限数组映射到同名键与固定前缀的路径表，不执行回调。
   * @param {object} item - Object.fromEntries 调用。
   * @returns {object|undefined} 确定的键与对应路径。
   */
  function pathTable(item) {
    if (item.expression.getText() !== 'Object.fromEntries') return;
    const map = item.arguments[0];
    if (!map || !ts.isCallExpression(map) || map.expression.name?.text !== 'map') return;
    const list = value(map.expression.expression);
    const fn = map.arguments[0];
    if (!list || !ts.isArrayLiteralExpression(list) || !fn || !ts.isArrowFunction(fn)
        || fn.parameters.length !== 1 || !ts.isArrayLiteralExpression(fn.body)) return;
    const name = fn.parameters[0].name.text;
    const [key, path] = fn.body.elements;
    if (!name || !key || !ts.isIdentifier(key) || key.text !== name ||
        !path || !ts.isBinaryExpression(path) || path.operatorToken.kind !== ts.SyntaxKind.PlusToken ||
        !ts.isIdentifier(path.right) || path.right.text !== name) return;
    const prefix = literal(path.left);
    if (!prefix?.startsWith('/')) return;
    const fields = new Map();
    let dynamic = false;
    for (const element of list.elements) {
      const suffix = literal(element);
      if (suffix === undefined) {
        dynamic = true;
      } else {
        fields.set(suffix, ts.factory.createStringLiteral(prefix + suffix));
      }
    }
    return {fields, dynamic};
  }

  /**
   * 依照展开顺序保留确定的属性，后续未知展开可能覆盖之前的属性。
   * @param {object} node - 配置或参数对象。
   * @returns {object} 属性索引和是否包含未知键。
   */
  function object(node) {
    const fields = new Map();
    const item = value(node);
    if (item && ts.isCallExpression(item)) {
      const table = pathTable(item);
      if (table) return table;
    }
    if (!item || !ts.isObjectLiteralExpression(item)) return {fields, dynamic:!!node};
    let dynamic = false;
    for (const prop of item.properties) {
      if (ts.isSpreadAssignment(prop)) {
        const spread = object(prop.expression);
        if (spread.dynamic) {
          dynamic = true;
          fields.clear();
        }
        for (const [key, field] of spread.fields) fields.set(key, field);
      } else {
        const key = prop.name?.text ?? literal(prop.name?.expression);
        if (key === undefined) {
          dynamic = true;
          fields.clear();
        } else {
          fields.set(key, prop.initializer ?? prop.name);
        }
      }
    }
    return {fields, dynamic};
  }

  /**
   * 保留字符串拼接和模板内的未知路径段。
   * @param {object} node - 地址表达式。
   * @returns {string} 带占位符的请求路径。
   */
  function url(node) {
    const item = value(node);
    if (!item) throw Error('缺少请求地址');
    if (ts.isTemplateExpression(item)) {
      return item.head.text + item.templateSpans.map(span => url(span.expression) + span.literal.text).join('');
    }
    if (ts.isBinaryExpression(item) && item.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      return url(item.left) + url(item.right);
    }
    return literal(item) ?? '{}';
  }

  const args = call.arguments;
  const first = value(args[0]);
  const byConfig = !verb && first && ts.isObjectLiteralExpression(first);
  const index = byConfig ? 0 : ['post','put','patch'].includes(verb) ? 2 : 1;
  const {fields, dynamic} = object(args[index]);
  if (dynamic || fields.has('baseURL')) throw Error('请求配置或 baseURL 需要人工核对');
  const method = verb ?? (fields.has('method') ? literal(fields.get('method')) : 'get');
  if (!method) throw Error('动态 HTTP 方法');
  const address = url(byConfig ? fields.get('url') : first).split('#', 1)[0];
  if (!address.startsWith('/') || address.startsWith('//')) throw Error('需要明确的网关相对路径');
  const separator = address.indexOf('?');
  const path = separator < 0 ? address : address.slice(0, separator);
  const query = separator < 0 ? '' : address.slice(separator + 1);
  let param = value(fields.get('params'));
  const searchParams = param && ts.isNewExpression(param) && param.expression.getText() === 'URLSearchParams';
  if (searchParams) {
    param = param.arguments?.[0];
  }
  const keys = object(param);
  const names = [...new URLSearchParams(query).keys()];
  const params = [...new Set([...keys.fields.keys(), ...names.filter(name => !name.includes('{}'))])];
  const paramsDynamic = keys.dynamic || !!(searchParams && !param) || names.some(name => name.includes('{}'));
  return {path, verb:method.toUpperCase(), params, paramsDynamic, basePrefix:basePrefix(call.expression)};
}

/**
 * 仅展开以请求为返回值、输入为有限字符串数组的 map 回调。
 * @param {object} call - 待分析的 HTTP 调用。
 * @returns {Array} 实参绑定列表，未知时保持原调用。
 */
function arrayBindings(call) {
  const fn = call.parent;
  if (!ts.isArrowFunction(fn) || fn.body !== call || !fn.parameters.length) return [undefined];
  const map = fn.parent;
  if (!ts.isCallExpression(map) || map.arguments[0] !== fn || !ts.isPropertyAccessExpression(map.expression) ||
      map.expression.name.text !== 'map') return [undefined];
  const input = map.expression.expression;
  if (!ts.isArrayLiteralExpression(input) || !input.elements.length || input.elements.length > 128 ||
      !input.elements.every(ts.isStringLiteral)) return [undefined];
  const symbol = checker.getSymbolAtLocation(fn.parameters[0].name);
  return symbol ? input.elements.map(literal => ({symbol,literal})) : [undefined];
}

for (const row of records) {
  const source = sources.get(resolve(row.file));
  if (!source) continue;
  /**
   * 逐处提取请求，保留无法解析的位置，继续扫描后续调用。
   * @param {object} node - TypeScript 语法节点。
   */
  function visit(node) {
    if (ts.isCallExpression(node)) {
      if (/(?:^|\/)vite\.config\.[cm]?[jt]s$/.test(row.file)) {
        const prefix = middlewarePrefix(node);
        if (prefix?.startsWith('/')) (row.middleware ??= []).push({prefix, line: source.getLineAndCharacterOfPosition(node.getStart()).line + 1});
      }
      const callee = node.expression.getText(source);
      const match = /^(axios|request)(?:\.(get|post|delete|put|patch|head|options|request))?$/.exec(callee);
      if (match) {
        const line = source.getLineAndCharacterOfPosition(node.getStart()).line + 1;
        for (const binding of arrayBindings(node)) {
          try {
            row.calls.push({line, ...request(node, match[2] === 'request' ? undefined : match[2], binding)});
          } catch (error) {
            row.unparsed.push({line, reason:error.message});
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
}
writeFileSync(output, JSON.stringify(records));
