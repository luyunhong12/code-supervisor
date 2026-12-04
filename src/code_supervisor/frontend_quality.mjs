/** @file 用 ESLint 原生规则检查选定文件的复杂度与函数规模。 */
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, extname } from "node:path";
const [input, output] = process.argv.slice(2);
const { root, files, options } = JSON.parse(readFileSync(input, "utf8"));
const requireProject = createRequire(resolve(root, "package.json"));
const { Linter } = requireProject("eslint");
const results = [];
for (const file of files) {
  try {
    const extension = extname(file);
    const ts = [".ts", ".tsx", ".mts", ".cts"].includes(extension);
    const parser = requireProject(
      extension === ".vue"
        ? "vue-eslint-parser"
        : ts
          ? "@typescript-eslint/parser"
          : "espree",
    );
    const parserOptions = { ecmaFeatures: { jsx: true } };
    if (
      extension === ".vue" &&
      /<script\b[^>]*\blang\s*=\s*['"]ts['"]/u.test(
        readFileSync(resolve(root, file), "utf8"),
      )
    ) {
      parserOptions.parser = requireProject("@typescript-eslint/parser");
    }
    const source = readFileSync(resolve(root, file), "utf8");
    if (extension === ".vue") {
      const parsed = parser.parseForESLint(source, {
        ...parserOptions,
        ecmaVersion: "latest",
        sourceType: "module",
      });
      const fragment = parsed.services.getDocumentFragment();
      const errors = fragment.errors.filter(
        (error) =>
          error.code !==
          "non-void-html-element-start-tag-with-trailing-solidus",
      );
      if (errors.length)
        throw new Error(
          `Vue 解析不完整：${errors.map((error) => error.message).join("; ")}`,
        );
      for (const element of fragment.children) {
        if (
          element.type === "VElement" &&
          element.name === "script" &&
          element.startTag.attributes.some(
            (attribute) => attribute.key?.name === "src",
          )
        )
          throw new Error(
            "Vue 外部 script 需单独纳入源码检查，不能算组件复杂度通过",
          );
      }
    }
    const messages = new Linter().verify(
      readFileSync(resolve(root, file), "utf8"),
      [
        {
          files: ["**/*.{js,cjs,mjs,jsx,ts,tsx,mts,cts,vue}"],
          languageOptions: {
            parser,
            ecmaVersion: "latest",
            sourceType: extension === ".cjs" ? "commonjs" : "module",
            parserOptions,
          },
          linterOptions: { noInlineConfig: true },
          rules: {
            complexity: ["error", options.complexity ?? 10],
            "max-depth": ["error", options.max_depth ?? 4],
            "max-params": ["error", options.max_params ?? 5],
            "max-statements": ["error", options.max_statements ?? 40],
            "max-lines-per-function": [
              "error",
              {
                max: options.max_lines ?? 80,
                skipBlankLines: true,
                skipComments: true,
                IIFEs: true,
              },
            ],
            "max-nested-callbacks": ["error", options.max_callbacks ?? 3],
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
writeFileSync(output, JSON.stringify(results));
