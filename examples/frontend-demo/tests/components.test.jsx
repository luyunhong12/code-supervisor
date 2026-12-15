/** @file 验证 Vue/React 组件对用户的可观察结果及异步校验边界。 */
import { describe, it, expect, afterEach } from 'vitest';
import { mount } from '@vue/test-utils';
import { render, screen, cleanup } from '@testing-library/react';
import Welcome from '../src/Welcome.jsx';
import WelcomePanel from '../src/WelcomePanel.vue';
import { createId } from '../src/contracts.mjs';

afterEach(cleanup);
describe('component contracts', () => {
  it('renders the React greeting as a heading', () => {
    render(<Welcome />);
    expect(screen.getByRole('heading').textContent).toBe('Hello');
  });
  it('renders Vue props and emits confirmation', async () => {
    const warnings = [];
    /**
     * 收集渲染过程的警告，供测试确认组件没有异常。
     * @param {string} message Vue 报告的警告文本。
     */
    function collectWarning(message) {
      warnings.push(message);
    }
    const wrapper = mount(WelcomePanel, { props: { name: '测试者' }, global: { config: { warnHandler: collectWarning } } });
    expect(wrapper.text()).toBe('Hello 测试者');
    await wrapper.get('button').trigger('click');
    expect(wrapper.emitted('confirm')).toEqual([[]]);
    expect(warnings).toEqual([]);
    wrapper.unmount();
  });
  it('keeps native DOM events separate from component confirmation', async () => {
    let confirmations = 0;
    /** 统计组件主动发出的确认事件次数。 */
    function countConfirmation() {
      confirmations += 1;
    }
    const wrapper = mount(WelcomePanel, { props: { onConfirm: countConfirmation } });
    await wrapper.get('button').trigger('confirm');
    expect(confirmations).toBe(0);
    await wrapper.get('button').trigger('click');
    expect(confirmations).toBe(1);
    wrapper.unmount();
  });
  it('uses the Vue default name', () => {
    const wrapper = mount(WelcomePanel);
    expect(wrapper.text()).toBe('Hello 访客');
    wrapper.unmount();
  });
  it('normalizes valid identifiers and rejects blank names', async () => {
    await expect(createId({ name: ' x ' })).resolves.toBe('x');
    await expect(createId({ name: ' ' })).rejects.toMatchObject({ name: 'TypeError', message: '名称不能为空' });
  });
});
