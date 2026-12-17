import type { KindleBridge, SettingsBridge } from './kindle';

declare global {
  interface Window {
    kindle: KindleBridge;
    appSettings: SettingsBridge;
  }
}

export {};
