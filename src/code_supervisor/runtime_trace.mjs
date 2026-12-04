/** @file 在独立 Node 场景内收集实际模块解析边，标明无法跟踪的进程边界。 */
import { registerHooks } from 'node:module';
import { writeFileSync } from 'node:fs';
import { relative, isAbsolute, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
const {root, report, scenario, run_id} = JSON.parse(new URL(import.meta.url).searchParams.get('config'));
const modules = new Set(), edges = new Map(), unsupported = new Set();
/**
 * 将工程内模块 URL 转换为相对路径。
 * @param {string} url - 模块解析结果 URL。
 * @returns {string|null} 自有模块路径或外部标记。
 */
const local = url => {
  if (!url?.startsWith('file:')) return null;
  const name = relative(root, fileURLToPath(url)).split(sep).join('/');
  return name && !isAbsolute(name) && name !== '..' && !name.startsWith('../') && !name.split('/').includes('node_modules') ? name : null;
};
/**
 * 归一化内建模块与外部包名称。
 * @param {string} specifier - 原始模块请求。
 * @param {string} url - 实际解析结果 URL。
 * @returns {string} 用于边界策略匹配的外部名称。
 */
const dependency = (specifier, url) => {
  if (url.startsWith('node:')) return url;
  if (url.startsWith('file:')) {
    const pieces = fileURLToPath(url).split(sep);
    const index = pieces.lastIndexOf('node_modules');
    if (index >= 0) return pieces[index + 1]?.startsWith('@') ? pieces.slice(index + 1, index + 3).join('/') : pieces[index + 1];
  }
  return specifier;
};
process.once('exit', () => writeFileSync(report, JSON.stringify({version: 1, scenario, run_id,
  modules: [...modules].sort(), edges: [...edges.values()], unsupported: [...unsupported].sort()})));
registerHooks({
  /**
   * 收集实际解析边并保留原生模块解析结果。
   * @param {string} specifier - 原始模块请求。
   * @param {object} context - 包含调用方 URL 的解析上下文。
   * @param {Function} nextResolve - Node 后续解析器。
   * @returns {object} 未修改的原生解析结果。
   */
  resolve(specifier, context, nextResolve) {
    const result = nextResolve(specifier, context);
    const source = local(context.parentURL), target = local(result.url);
    if (source) modules.add(source);
    if (target) modules.add(target);
    if (['node:child_process','node:worker_threads'].includes(result.url)) unsupported.add(result.url);
    if (source) {
      const name = target || dependency(specifier, result.url);
      const edge = {source, target: name, external: !target};
      edges.set(JSON.stringify(edge), edge);
    }
    return result;
  }
});
