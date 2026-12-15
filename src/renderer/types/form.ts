// 表单状态与持久化设置的区别：表单里的数字字段对应原生 input 的 string value，
// 写入任务或 settings.json 时再按原实现转换为 number。
import type {
  FitMode,
  LanguageCode,
  OutputFormat,
  PreviewView,
  SpreadMode,
  ThemeName,
  VirtualPanelsMode,
} from './kindle';

export interface FormState {
  device: string;
  customWidth: string;
  customHeight: string;
  format: OutputFormat;
  outputDir: string;
  rightToLeft: boolean;
  fitMode: FitMode;
  upscale: boolean;
  marginPx: string;
  spreadMode: SpreadMode;
  cropMargins: boolean;
  cropPageNumbers: boolean;
  cropPower: string;
  grayscale: boolean;
  autocontrast: boolean;
  autolevel: boolean;
  gamma: string;
  jpegQuality: string;
  virtualPanels: VirtualPanelsMode;
  autoTransfer: boolean;
  view: PreviewView;
  language: LanguageCode;
  theme: ThemeName;
}

export interface FileEntry {
  path: string;
  name: string;
  probe: import('./kindle').ProbeResult;
  checked: boolean;
}
