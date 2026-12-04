/** @file 按 TypeScript AST 检查原生类型接口的中文文档契约。 */
import { createRequire } from 'node:module';
import { resolve } from 'node:path';

/**
 * 检查 TypeScript、TSX 和声明文件，保留原文件行号。
 * @param {string} root - 项目根目录。
 * @param {string} file - 源文件相对路径及语法后缀。
 * @param {string} text - 待检查的完整源码或脚本片段。
 * @param {boolean} parametersOnly - 是否只检查参数说明。
 * @param {number} offset - 脚本片段在原文件中的起始行偏移。
 * @param {boolean} header - 外层组件是否已经提供中文文件说明。
 * @returns {object[]} 具有实际行号和规则标识的诊断。
 */
export function typescriptDocs(root, file, text, parametersOnly = false, offset = 0, header = false) {
  const require = createRequire(resolve(root, 'package.json'));
  const ts = require('typescript');
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true,
    file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const chinese = /[\u4e00-\u9fff]/u;
  const messages = [];
  /**
   * 记录规则和实际行号。
   * @param {object} node - 被检查节点。
   * @param {string} ruleId - 稳定规则标识。
   * @param {string} message - 中文诊断内容。
   */
  const report = (node, ruleId, message) => messages.push({ruleId, message, severity: 2,
    line: offset + source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1});
  for (const error of source.parseDiagnostics) messages.push({fatal: true, severity: 2,
    ruleId: 'TS-DOC-PARSE', message: ts.flattenDiagnosticMessageText(error.messageText, '\n'),
    line: offset + source.getLineAndCharacterOfPosition(error.start || 0).line + 1});
  if (messages.length) return messages;
  /**
   * 读取原生文档的文本片段。
   * @param {*} value - 字符串或文档片段数组。
   * @returns {string} 合并后的说明。
   */
  const flatten = value => typeof value === 'string' ? value : value?.map(p => p.text || '').join('') || '';
  const docCache = new WeakMap();
  /**
   * 取得紧邻声明的文档并缓存解析结果。
   * @param {object} node - 原生语法节点。
   * @returns {object|undefined} 文档节点或缺失标记。
   */
  const docs = node => {
    if (docCache.has(node)) return docCache.get(node);
    let doc = node.jsDoc?.at(-1);
    if (!doc) {
      const ranges = [...(ts.getLeadingCommentRanges(text, node.pos) || []), ...(ts.getTrailingCommentRanges(text, node.pos) || [])];
      const range = ranges.filter(r => text.slice(r.pos, r.pos + 3) === '/**' && !text.slice(r.end, node.getStart(source)).trim()).at(-1);
      if (range) doc = ts.parseIsolatedJSDocComment(text, range.pos, range.end - range.pos).jsDoc;
    }
    docCache.set(node, doc);
    return doc;
  };
  /**
   * 列出声明的文档标签。
   * @param {object} node - 声明节点。
   * @returns {object[]} 全部文档标签。
   */
  const tags = node => Array.from(docs(node)?.tags || []);
  /**
   * 提取声明摘要。
   * @param {object} node - 声明节点。
   * @returns {string} 用途说明。
   */
  const description = node => flatten(docs(node)?.comment);
  /**
   * 定位变量或成员持有的函数文档。
   * @param {object} node - 函数或声明节点。
   * @returns {object} 应关联文档的节点。
   */
  const anchor = node => {
    if (!node.parent) return node;
    while (ts.isCallExpression(node.parent) && ['memo','forwardRef','React.memo','React.forwardRef'].includes(node.parent.expression.getText(source))) node = node.parent;
    if (ts.isVariableDeclaration(node.parent) && node.parent.parent.declarations.length === 1)
      return node.parent.parent.parent;
    if (ts.isPropertyDeclaration(node.parent) || ts.isPropertyAssignment(node.parent)) return node.parent;
    return node;
  };
  /**
   * 识别需要参数契约的命名接口。
   * @param {object} node - 候选语法节点。
   * @returns {boolean} 是否属于函数接口。
   */
  const functionKind = node => ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node) ||
    ts.isConstructorDeclaration(node) || ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node) ||
    ts.isMethodSignature(node) || ts.isIndexSignatureDeclaration(node) || ts.isCallSignatureDeclaration(node) || ts.isConstructSignatureDeclaration(node) ||
    ts.isFunctionTypeNode(node) || ts.isConstructorTypeNode(node) ||
    ((ts.isArrowFunction(node) || ts.isFunctionExpression(node)) &&
      (ts.isVariableDeclaration(node.parent) || ts.isPropertyDeclaration(node.parent) || ts.isPropertyAssignment(node.parent) || (ts.isCallExpression(node.parent) && ["memo","forwardRef","React.memo","React.forwardRef"].includes(node.parent.expression.getText(source)))));
  /**
   * 识别需要用途说明的类型声明与成员。
   * @param {object} node - 候选语法节点。
   * @returns {boolean} 是否需要声明说明。
   */
  const declaredKind = node => ts.isClassDeclaration(node) || ts.isInterfaceDeclaration(node) ||
    ts.isTypeAliasDeclaration(node) || ts.isEnumDeclaration(node) || ts.isEnumMember(node) ||
    ts.isPropertySignature(node) || ts.isPropertyDeclaration(node) || ts.isModuleDeclaration(node) || ts.isNamedTupleMember(node);
  /**
   * 复用函数对内联参数成员的精确说明。
   * @param {object} node - 内联类型的成员节点。
   * @returns {string} 对应成员的参数说明。
   */
  const parameterMemberDescription = node => {
    if (!ts.isPropertySignature(node)) return '';
    const parts = [];
    let owner = node;
    while (owner && !ts.isParameter(owner)) {
      if (ts.isPropertySignature(owner)) parts.unshift(owner.name.getText(source).replace(/^['"]|['"]$/g, ''));
      owner = owner.parent;
    }
    if (!owner || !owner.parent.parameters) return '';
    const annotations = tags(anchor(owner.parent)).filter(t => ['param','arg','argument'].includes(t.tagName.text));
    const roots = annotations.filter(t => !t.name?.getText(source).includes('.'));
    const name = ts.isIdentifier(owner.name) ? owner.name.text : roots[owner.parent.parameters.indexOf(owner)]?.name?.getText(source);
    const match = annotations.find(t => t.name?.getText(source) === [name,...parts].join('.'));
    return flatten(match?.comment);
  };
  /**
   * 核对独立用途说明。
   * @param {object} node - 被检查声明。
   * @param {object} docNode - 持有文档的节点。
   */
  const summary = (node, docNode) => {
    if (!chinese.test(description(docNode) || parameterMemberDescription(node))) report(node, 'TS-DOC-SUMMARY', '声明缺少紧邻的中文 JSDoc/TSDoc 用途说明。');
  };
  const fileDocumented = (ts.getLeadingCommentRanges(text, 0) || []).some(range => {
    if (range.kind !== ts.SyntaxKind.MultiLineCommentTrivia || text.slice(range.pos,range.pos+3) !== '/**') return false;
    const doc = ts.parseIsolatedJSDocComment(text,range.pos,range.end-range.pos).jsDoc;
    return Array.from(doc?.tags || []).some(tag => ['file','fileoverview','module'].includes(tag.tagName.text) && chinese.test(flatten(tag.comment)));
  });
  if (!parametersOnly && !header && !fileDocumented)
    report(source, 'TS-DOC-FILE', '文件缺少中文 @file/@module 说明。');
  /**
   * 检查 Vue 运行时声明的逐成员说明。
   * @param {object} owner - 组件宏或选项节点。
   * @param {object} value - 静态接口表达式。
   */
  const runtimeMembers = (owner, value) => {
    if (!value || (!ts.isObjectLiteralExpression(value) && !ts.isArrayLiteralExpression(value))) {
      report(owner, 'TS-DOC-VUE', 'Vue 运行时接口使用动态声明，无法验证成员说明。');
      return;
    }
    for (const member of value.properties || value.elements) {
      const name = ts.isArrayLiteralExpression(value) ? (ts.isStringLiteral(member) ? member.text : null) :
        (member.name && (ts.isIdentifier(member.name) || ts.isStringLiteral(member.name)) ? member.name.text : null);
      if (name === null || !chinese.test(description(member))) report(member, 'TS-DOC-VUE', 'Vue 接口成员缺少可静态核对的中文说明。');
    }
  };
  const localTypes = new Map();
  source.forEachChild(node => {if (ts.isInterfaceDeclaration(node) || ts.isTypeAliasDeclaration(node)) localTypes.set(node.name.text, node);});
  /**
   * 确认 Vue 类型成员可在本文件中展开，拒绝间接外部引用和循环别名。
   * @param {object|undefined} node - 宏参数或本地类型声明。
   * @param {Set} seen - 当前展开路径已经访问的节点。
   * @returns {boolean} 是否拥有完整的本地成员声明。
   */
  const localShape = (node, seen = new Set()) => {
    if (!node || seen.has(node)) return false;
    const visited = new Set(seen).add(node);
    if (ts.isInterfaceDeclaration(node)) return (node.heritageClauses || []).every(clause =>
      clause.types.every(base => localShape(localTypes.get(base.expression.getText(source)), visited)));
    if (ts.isTypeAliasDeclaration(node) || ts.isParenthesizedTypeNode(node)) return localShape(node.type, visited);
    if (ts.isTypeReferenceNode(node)) return localShape(localTypes.get(node.typeName.getText(source)), visited);
    if (ts.isIntersectionTypeNode(node) || ts.isUnionTypeNode(node)) return node.types.every(part => localShape(part, visited));
    return ts.isTypeLiteralNode(node) || ts.isFunctionTypeNode(node);
  };
  /**
   * 遍历类型声明并核对参数、结果及类型参数。
   * @param {object} node - 当前语法节点。
   */
  const visit = node => {
    let docNode = anchor(node);
    if ((ts.isFunctionTypeNode(node) || ts.isConstructorTypeNode(node)) && ts.isTypeAliasDeclaration(node.parent)) docNode = node.parent;
    if (!parametersOnly && (declaredKind(node) || functionKind(node))) summary(node, docNode);
    const annotations = tags(docNode);
    if (functionKind(node)) {
      const documented = new Map();
      for (const tag of annotations.filter(t => ['param','arg','argument'].includes(t.tagName.text))) {
        const name = tag.name?.getText(source) || '';
        if (documented.has(name)) report(tag, 'TS-DOC-PARAM', `参数说明重复：${name}`);
        documented.set(name, flatten(tag.comment));
      }
      const actual = new Set();
      for (const parameter of node.parameters) {
        if (parameter.name.getText(source) === 'this') continue;
        const binding = parameter.name;
        if (ts.isIdentifier(binding)) actual.add(binding.text);
        else {
          // 解构根参数由位置对应的 @param 名称说明，成员以 root.member 逐项说明。
          const roots = [...documented.keys()].filter(name => !name.includes('.'));
          const rootName = roots[node.parameters.indexOf(parameter)];
          if (!rootName) {report(parameter, 'TS-DOC-PARAM', '解构参数缺少命名的根 @param 说明。'); continue;}
          actual.add(rootName);
          /**
           * 枚举解构参数的逐成员路径。
           * @param {object} pattern - 解构语法节点。
           * @param {string} prefix - 根参数或父成员路径。
           */
          const members = (pattern, prefix) => {
            for (const element of pattern.elements) {
              if (ts.isOmittedExpression(element)) continue;
              const part = element.propertyName?.getText(source).replace(/^['"]|['"]$/g,'') || element.name.getText(source);
              const path = prefix + '.' + part;
              actual.add(path);
              if (ts.isObjectBindingPattern(element.name) || ts.isArrayBindingPattern(element.name)) members(element.name, path);
            }
          };
          members(binding, rootName);
        }
      }
      for (const name of actual) if (!chinese.test(documented.get(name) || '')) report(node, 'TS-DOC-PARAM', `参数 ${name} 缺少中文 @param 说明。`);
      for (const name of documented.keys()) if (!actual.has(name)) report(node, 'TS-DOC-PARAM', `@param 引用了不存在的参数：${name}`);
      if (!parametersOnly) {
        let returns = false, throws = false, yields = false;
        /**
         * 检测当前函数的返回、抛错和生成行为。
         * @param {object} child - 函数体内节点。
         */
        const body = child => {
          if (child !== node && ts.isFunctionLike(child)) return;
          if (ts.isReturnStatement(child) && child.expression) returns = true;
          if (ts.isThrowStatement(child)) throws = true;
          if (ts.isYieldExpression(child)) yields = true;
          ts.forEachChild(child, body);
        };
        if (node.body) body(node);
        if (ts.isArrowFunction(node) && !ts.isBlock(node.body)) returns = true;
        const type = node.type?.getText(source);
        if (type && !['void','never','undefined','Promise<void>','Promise<never>'].includes(type.replace(/\s/g,''))) returns = true;
        for (const [needed, names, label] of [[returns,['returns','return'],'returns'],[throws,['throws','exception'],'throws'],[yields,['yields','yield'],'yields']]) {
          if (needed && !annotations.some(tag => names.includes(tag.tagName.text) && chinese.test(flatten(tag.comment))))
            report(node, 'TS-DOC-RESULT', `缺少中文 @${label} 语义说明。`);
        }
      }
    }
    if (!parametersOnly) {
      for (const parameter of node.typeParameters || []) {
        const tag = annotations.find(t => ['typeParam','template'].includes(t.tagName.text) &&
          (t.typeParameters?.some(p => p.name.text === parameter.name.text) || flatten(t.comment).trim().startsWith(parameter.name.text + ' ')));
        if (!tag || !chinese.test(flatten(tag.comment))) report(parameter, 'TS-DOC-TYPEPARAM', `类型参数 ${parameter.name.text} 缺少中文 @typeParam/@template 说明。`);
      }
      for (const tag of annotations) if (['param','returns','return','throws','exception','yields','yield','typeParam','template'].includes(tag.tagName.text) && !chinese.test(flatten(tag.comment)))
        report(tag, 'TS-DOC-TAG', `@${tag.tagName.text} 缺少中文语义说明。`);
      if (ts.isCallExpression(node) && ['defineProps','defineEmits'].includes(node.expression.getText(source)) && !node.typeArguments?.length) runtimeMembers(node, node.arguments[0]);
      if (file.includes('.vue.') && ts.isPropertyAssignment(node) && ['props','emits'].includes(node.name.getText(source))) {
        const owner = node.parent.parent;
        if (ts.isExportAssignment(owner) || (ts.isCallExpression(owner) && owner.expression.getText(source) === 'defineComponent')) runtimeMembers(node, node.initializer);
      }
      if (ts.isCallExpression(node) && ['defineProps','defineEmits'].includes(node.expression.getText(source)) && node.typeArguments?.length) {
        const type = node.typeArguments[0];
        if (!localShape(type)) report(node, 'TS-DOC-VUE', '外部 Vue 类型契约须单独纳入检查，当前无法验证其成员说明。');
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return messages;
}
