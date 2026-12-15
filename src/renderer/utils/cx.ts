type ClassValue = string | false | null | undefined;

/** 拼接 className：过滤条件表达式，仅用于组合 CSS Modules 类名。 */
export function cx(...values: ClassValue[]): string {
  return values.filter(Boolean).join(' ');
}
