/** @file 执行独立的 JavaScript 文档检查，不继承项目关闭规则或自动修复设置。 */
import { typescriptDocs } from "./typescript_docs.mjs";
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, extname } from "node:path";

const [manifestPath, reportPath] = process.argv.slice(2);
const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
const cn = /[\u4e00-\u9fff]/u;

/**
 * 创建中文说明与组件接口的补充规则，JSDoc 语法和契约交给标准插件。
 * @param {object} context - ESLint 提供的源码及诊断接口。
 * @returns {object} AST 访问器集合。
 */
function create(context) {
  const { parse, tokenizers } = context.settings.supervisorParser;
  const source = context.sourceCode;
  const paramsOnly = manifest.parametersOnly;
  /**
   * 提交节点诊断。
   * @param {object} node - 违规节点。
   * @param {string} message - 诊断文字。
   */
  const report = (node, message) => context.report({ node, message });
  /**
   * 解析紧邻的 JSDoc 块。
   * @param {object} comment - 候选注释。
   */
  const description = (comment) => {
    if (comment?.type !== "Block" || !comment.value.startsWith("*"))
      return null;
    return parse(`/*${comment.value}*/`, {
      spacing: "preserve",
      tokenizers: [
        tokenizers.tag(),
        tokenizers.type(),
        (spec) =>
          [
            "param",
            "arg",
            "argument",
            "property",
            "prop",
            "typedef",
            "callback",
          ].includes(spec.tag)
            ? tokenizers.name()(spec)
            : spec,
        tokenizers.description("preserve"),
      ],
    })[0];
  };
  /**
   * 读取节点之前的连续注释。
   * @param {object} node - 语法节点。
   */
  const preceding = (node) => {
    const comment = source.getCommentsBefore(node).at(-1);
    return comment &&
      source.text.slice(comment.range[1], node.range[0]).trim() === ""
      ? description(comment)
      : null;
  };
  /**
   * 获取非计算属性名称。
   * @param {object} node - 属性节点。
   */
  const key = (node) => !node.computed && (node.key?.name ?? node.key?.value);
  /**
   * 核对组件接口的逐成员说明。
   * @param {object} node - 接口表达式。
   * @param {string} kind - 接口类别。
   */
  const checkMembers = (node, kind) => {
    if (!node || !["ObjectExpression", "ArrayExpression"].includes(node.type)) {
      report(
        node || source.ast,
        `${kind} 使用动态或外部声明，无法静态核对逐项说明，请人工审查。`,
      );
      return;
    }
    for (const member of node.properties || node.elements) {
      if (!member) continue;
      const name = node.type === "ArrayExpression" ? member.value : key(member);
      if (typeof name !== "string") {
        report(member, `${kind} 的展开或计算名称无法静态核对，请人工审查。`);
        continue;
      }
      if (!cn.test(preceding(member)?.description || "")) {
        report(member, `${kind} ${name} 缺少紧邻的中文 JSDoc 说明。`);
      }
    }
  };
  return {
    /**
     * 检查模块和 Vue 脚本说明。
     * @param {object} node - 程序节点。
     */
    Program(node) {
      const comments = source.getAllComments();
      const first = node.body[0]?.range[0] ?? Infinity;
      const fileDoc = comments
        .filter((c) => c.range[0] < first)
        .some((c) => {
          const doc = description(c);
          return doc?.tags.some(
            (t) =>
              ["file", "fileoverview", "module"].includes(t.tag) &&
              cn.test(t.description),
          );
        });
      const fragment = source.parserServices.getDocumentFragment?.();
      for (const element of fragment?.children || []) {
        if (element.type !== "VElement" || element.name !== "script") continue;
        for (const attribute of element.startTag.attributes) {
          if (
            attribute.key?.name === "src" ||
            (attribute.key?.name === "lang" &&
              !["js", "javascript"].includes(attribute.value?.value))
          ) {
            report(
              element,
              "Vue 外部 script 或非 JavaScript 语言不在当前文档检查范围，请单独配置检查。",
            );
          }
        }
      }
      const header = fragment?.comments?.find(
        (c) =>
          c.type === "HTMLComment" &&
          source.text.slice(0, c.range[0]).trim() === "",
      );
      if (!paramsOnly && !fileDoc && !cn.test(header?.value || "")) {
        report(
          node,
          "文件缺少中文 @file/@module 说明；Vue 也可使用文件开头的 HTML 组件说明。",
        );
      }
      for (const error of fragment?.errors || []) {
        // Vue SFC 允许普通 HTML 元素自闭合，与 eslint-plugin-vue 的默认约定一致。
        if (
          error.code === "non-void-html-element-start-tag-with-trailing-solidus"
        )
          continue;
        report(node, `Vue 模板解析不完整：${error.message}`);
      }
      for (const comment of comments) {
        const doc = description(comment);
        if (!doc) continue;
        const tags = doc.tags.filter((t) =>
          paramsOnly
            ? ["param", "arg", "argument", "property", "prop"].includes(t.tag)
            : [
                "param",
                "arg",
                "argument",
                "returns",
                "return",
                "throws",
                "exception",
                "yields",
                "yield",
                "property",
                "prop",
              ].includes(t.tag),
        );
        for (const tag of tags) {
          if (!cn.test(tag.description))
            report(comment, `@${tag.tag} ${tag.name || ""} 缺少中文语义说明。`);
        }
      }
    },
    /**
     * 检查 Vue 编译宏接口。
     * @param {object} node - 调用节点。
     */
    CallExpression(node) {
      if (paramsOnly) return;
      if (
        node.callee.type === "Identifier" &&
        ["defineProps", "defineEmits"].includes(node.callee.name)
      ) {
        checkMembers(
          node.arguments[0],
          node.callee.name === "defineProps" ? "Vue prop" : "Vue event",
        );
      }
    },
    /**
     * 检查选项式组件接口。
     * @param {object} node - 属性节点。
     */
    Property(node) {
      if (paramsOnly) return;
      // 限定 Vue 组件对象，避免把业务数据中名为 props/emits 的字段当作组件。
      if (!context.filename.endsWith(".vue")) return;
      const object = node.parent;
      const owner = object?.parent;
      const component =
        owner?.type === "ExportDefaultDeclaration" ||
        (owner?.type === "CallExpression" &&
          owner.callee.name === "defineComponent");
      if (component && ["props", "emits"].includes(key(node))) {
        checkMembers(
          node.value,
          key(node) === "props" ? "Vue prop" : "Vue event",
        );
      }
    },
    /**
     * 检查声明的中文语义说明。
     * @param {object} node - 函数或类节点。
     */
    "FunctionDeclaration, FunctionExpression, ArrowFunctionExpression, ClassDeclaration, ClassExpression"(
      node,
    ) {
      if (paramsOnly) return;
      let anchor = node;
      const wrapper = node.parent;
      const called = wrapper?.callee;
      if (
        wrapper?.type === "CallExpression" &&
        ((called.type === "Identifier" &&
          ["memo", "forwardRef"].includes(called.name)) ||
          (called.type === "MemberExpression" &&
            called.object.name === "React" &&
            ["memo", "forwardRef"].includes(called.property.name)))
      ) {
        anchor = wrapper;
        if (
          wrapper.parent?.type === "VariableDeclarator" &&
          wrapper.parent.parent.declarations.length === 1
        )
          anchor = wrapper.parent.parent;
      }
      if (
        ["MethodDefinition", "Property", "PropertyDefinition"].includes(
          node.parent?.type,
        )
      )
        anchor = node.parent;
      if (
        node.parent?.type === "VariableDeclarator" &&
        node.parent.parent.declarations.length === 1
      )
        anchor = node.parent.parent;
      if (anchor.parent?.type.startsWith("Export")) anchor = anchor.parent;
      const doc = preceding(anchor) || preceding(node);
      if (doc && !cn.test(doc.description))
        report(anchor, "函数、组件、Hook 或类的 JSDoc 摘要缺少中文用途说明。");
    },
  };
}

/**
 * 仅追踪单参数数值转换，保留校验原始十进制文本的人工复核入口。
 * @param {object} context - ESLint 规则上下文。
 * @returns {object} 整数判断调用访问器。
 */
function integerPrecision(context) {
  const source = context.sourceCode;
  /**
   * 沿词法作用域查找唯一声明。
   * @param {object} node - 待查询的标识符。
   * @returns {object|null} 声明节点或空值。
   */
  function definition(node) {
    if (node?.type !== "Identifier") return null;
    for (let scope = source.getScope(node); scope; scope = scope.upper) {
      const variable = scope.set.get(node.name);
      if (variable) return variable.defs.length === 1 ? variable.defs[0].node : null;
    }
    return null;
  }
  /**
   * 跟踪同一文件内的局部常量、返回分支和单参数包装调用。
   * @param {object} node - 实参或初始化表达式。
   * @param {Set} seen - 当前路径已访问的表达式。
   * @param {Map} bindings - 包装函数形参与调用实参的对应关系。
   * @returns {boolean} 存在可追踪的数值转换时为真。
   */
  function conversion(node, seen = new Set(), bindings = new Map()) {
    if (!node || seen.has(node) || seen.size >= 64) return false;
    const path = new Set(seen).add(node);
    if (node.type === "Identifier") {
      const decl = definition(node);
      if (bindings.has(decl)) return conversion(bindings.get(decl), path, bindings);
      return decl?.type === "VariableDeclarator" && decl.parent.kind === "const" &&
        conversion(decl.init, path, bindings);
    }
    if (node.type === "ConditionalExpression") {
      return conversion(node.consequent, path, bindings) || conversion(node.alternate, path, bindings);
    }
    if (node.type !== "CallExpression" || node.arguments.length !== 1) return false;
    if (node.callee.name === "Number" && !definition(node.callee)) {
      return node.arguments[0].type !== "Literal" || typeof node.arguments[0].value === "string";
    }
    const decl = definition(node.callee);
    const wrapper = decl?.type === "VariableDeclarator" && decl.parent.kind === "const" ? decl.init : decl;
    if (!wrapper || !["FunctionDeclaration", "ArrowFunctionExpression", "FunctionExpression"].includes(wrapper.type)
        || wrapper.params.length !== 1 || wrapper.params[0].type !== "Identifier" || wrapper.async || wrapper.generator) return false;
    const args = new Map(bindings).set(wrapper, node.arguments[0]);
    if (wrapper.body.type !== "BlockStatement") return conversion(wrapper.body, path, args);
    return wrapper.body.body.some(statement => statement.type === "ReturnStatement" &&
      conversion(statement.argument, path, args));
  }
  return {
    /**
     * 对转换后的整数校验保留复核位置。
     * @param {object} node - 调用表达式。
     */
    CallExpression(node) {
      if (node.callee.object?.name !== "Number" || definition(node.callee.object) ||
          !["isInteger", "isSafeInteger"].includes(node.callee.property?.name)) return;
      const arg = node.arguments[0];
      if (conversion(arg)) {
        context.report({node, message: "人工核对整数边界。Number 转换可能把带小数的文本舍入为整数，请在转换前验证原始有效位。"});
      }
    },
  };
}

const commonRules = {
  "jsdoc/check-param-names": "error",
  "jsdoc/check-property-names": "error",
  "jsdoc/check-tag-names": "error",
  "jsdoc/check-types": "error",
  "jsdoc/valid-types": "error",
  "jsdoc/require-param": ["error", { checkDestructured: true }],
  "jsdoc/require-param-description": "error",
  "jsdoc/require-param-type": "error",
  "jsdoc/require-property": "error",
  "jsdoc/require-property-description": "error",
  "jsdoc/require-property-type": "error",
  // 命名接口需要契约；表达式形式的简单内联回调不强制 JSDoc。
  "jsdoc/require-jsdoc": [
    "error",
    {
      require: {
        FunctionDeclaration: true,
        ClassDeclaration: true,
        MethodDefinition: true,
      },
      contexts: [
        "VariableDeclarator > ArrowFunctionExpression",
        "VariableDeclarator > FunctionExpression",
        "ExportDefaultDeclaration > ArrowFunctionExpression",
        "CallExpression[callee.name=/^(memo|forwardRef)$/] > ArrowFunctionExpression",
        "CallExpression[callee.name=/^(memo|forwardRef)$/] > FunctionExpression",
        'CallExpression[callee.object.name="React"][callee.property.name=/^(memo|forwardRef)$/] > ArrowFunctionExpression',
        'CallExpression[callee.object.name="React"][callee.property.name=/^(memo|forwardRef)$/] > FunctionExpression',
        'Property[value.type="FunctionExpression"]',
        'Property[value.type="ArrowFunctionExpression"]',
      ],
      enableFixer: false,
    },
  ],
  "supervisor/chinese-contract": "error",
};
const fullRules = {
  "supervisor/integer-precision": "warn",
  "jsdoc/require-description": "error",
  "jsdoc/require-returns": "error",
  "jsdoc/require-returns-check": "error",
  "jsdoc/require-returns-description": "error",
  "jsdoc/require-returns-type": "error",
  "jsdoc/require-throws": "error",
  "jsdoc/require-throws-description": "error",
  "jsdoc/require-throws-type": "error",
  "jsdoc/require-yields-description": "error",
  "jsdoc/require-yields-type": "error",
  "jsdoc/require-yields": "error",
  "jsdoc/require-yields-check": "error",
};
const results = [];
for (const file of manifest.files) {
  try {
    const directory = manifest.dependencyRoots?.[file] ?? manifest.root;
    const requireProject = createRequire(resolve(directory, "package.json"));
    const { Linter } = requireProject("eslint");
    const jsdoc = requireProject("eslint-plugin-jsdoc").default;
    const suffix = extname(file);
    const content = readFileSync(resolve(manifest.root, file), "utf8");
    if ([".ts", ".tsx", ".mts", ".cts"].includes(suffix)) {
      results.push({file, messages: typescriptDocs(directory, file, content, manifest.parametersOnly)});
      continue;
    }
    if (suffix === ".vue" && /<script\b[^>]*\blang\s*=\s*['"]tsx?['"]/u.test(content)) {
      const {parse: parseSfc} = requireProject("@vue/compiler-sfc");
      const {descriptor, errors} = parseSfc(content, {filename: file});
      if (errors.length) throw new Error(errors.map(e => e.message || e).join("; "));
      const messages = [];
      for (const block of [descriptor.script, descriptor.scriptSetup].filter(Boolean)) {
        if (block.src || !["ts", "tsx"].includes(block.lang)) throw new Error("Vue TypeScript 文档检查不接受外部或混合语言脚本");
        messages.push(...typescriptDocs(directory, file + "." + block.lang, block.content,
          manifest.parametersOnly, block.loc.start.line - 1, /^\s*<!--[\s\S]*?[\u4e00-\u9fff][\s\S]*?-->/u.test(content)));
      }
      results.push({file, messages});
      continue;
    }
    const parser =
      suffix === ".vue"
        ? requireProject("vue-eslint-parser")
        : requireProject("espree");
    const messages = new Linter().verify(
      readFileSync(resolve(manifest.root, file), "utf8"),
      [
        {
          files: ["**/*.{js,mjs,cjs,jsx,vue}"],
          languageOptions: {
            parser,
            ecmaVersion: "latest",
            sourceType: suffix === ".cjs" ? "commonjs" : "module",
            parserOptions: { ecmaFeatures: { jsx: true } },
          },
          linterOptions: { noInlineConfig: true },
          plugins: {
            jsdoc,
            supervisor: {
              rules: {
                "integer-precision": {meta: {schema: [], type: "problem"}, create: integerPrecision},
                "chinese-contract": {
                  meta: { schema: [], type: "suggestion" },
                  create,
                },
              },
            },
          },
          settings: {
            supervisorParser: requireProject("comment-parser"),
            jsdoc: { mode: "jsdoc", exemptDestructuredRootsFromChecks: false },
          },
          rules: {
            ...commonRules,
            ...(manifest.parametersOnly ? {} : fullRules),
          },
        },
      ],
      { filename: file },
    );
    results.push({ file, messages });
  } catch (error) {
    results.push({ file, error: error.message });
  }
}
writeFileSync(reportPath, JSON.stringify(results));
