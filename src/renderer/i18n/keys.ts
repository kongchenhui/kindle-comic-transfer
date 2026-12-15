// 生成所有合法文案键的联合类型，供 Toast、设备状态等“存 key 后渲染”的场景使用。
import type { TranslationSchema } from './resources';

type LeafKeys<T, Prefix extends string = ''> = {
  [K in keyof T & string]: T[K] extends string
    ? Prefix extends ''
      ? K
      : `${Prefix}.${K}`
    : LeafKeys<T[K], Prefix extends '' ? K : `${Prefix}.${K}`>;
}[keyof T & string];

export type TranslationKey = LeafKeys<TranslationSchema>;
