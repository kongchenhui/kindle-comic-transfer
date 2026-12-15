import type { KindleBridge } from './kindle';

declare global {
  interface Window {
    kindle: KindleBridge;
  }
}

export {};
