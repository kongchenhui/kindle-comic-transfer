// 唯一访问 preload 安全桥的入口；其余模块通过 services/kindle 调用。
import type { KindleBridge } from '../types/kindle';

export function getKindleBridge(): KindleBridge {
  return window.kindle;
}
