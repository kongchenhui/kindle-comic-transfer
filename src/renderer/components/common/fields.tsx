import { useRef, type KeyboardEvent, type PointerEvent } from 'react';

interface SwitchFieldProps {
  id: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  inline?: boolean;
}

export function SwitchField({ id, checked, onChange, label, inline = false }: SwitchFieldProps) {
  return (
    <label className={inline ? 'switch switch-inline' : 'switch'}>
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}

interface RangeFieldProps {
  id: string;
  label: string;
  outputId: string;
  outputValue: string;
  unit?: string;
  value: string;
  min: number;
  max: number;
  step: number;
  onChange: (value: string) => void;
  onCommit: () => void;
}

const ADJUST_KEYS = new Set([
  'ArrowLeft',
  'ArrowRight',
  'ArrowUp',
  'ArrowDown',
  'Home',
  'End',
  'PageUp',
  'PageDown',
]);

/**
 * 复刻原生 input=range 的事件分工：
 * - onChange 对应 input 事件，拖动过程中持续更新数值与回显；
 * - 松手 / 方向键调整后（原生 change 语义）才触发 onCommit 重新预览。
 */
export function RangeField({
  id,
  label,
  outputId,
  outputValue,
  unit,
  value,
  min,
  max,
  step,
  onChange,
  onCommit,
}: RangeFieldProps) {
  const valueAtGestureStartRef = useRef<string | null>(null);

  const startGesture = (currentValue: string) => {
    valueAtGestureStartRef.current = currentValue;
  };

  const commitGesture = (currentValue: string) => {
    if (
      valueAtGestureStartRef.current !== null &&
      valueAtGestureStartRef.current !== currentValue
    ) {
      valueAtGestureStartRef.current = null;
      onCommit();
    }
  };

  const handlePointerDown = (event: PointerEvent<HTMLInputElement>) => {
    startGesture(event.currentTarget.value);
  };

  const handlePointerUp = (event: PointerEvent<HTMLInputElement>) => {
    commitGesture(event.currentTarget.value);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (ADJUST_KEYS.has(event.key)) startGesture(event.currentTarget.value);
  };

  const handleKeyUp = (event: KeyboardEvent<HTMLInputElement>) => {
    if (ADJUST_KEYS.has(event.key)) commitGesture(event.currentTarget.value);
  };

  return (
    <label className="field">
      <span className="field-label">
        {label} <output id={outputId}>{outputValue}</output>
        {unit ? ` ${unit}` : ''}
      </span>
      <input
        id={id}
        className="range"
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onPointerDown={handlePointerDown}
        onPointerUp={handlePointerUp}
        onKeyDown={handleKeyDown}
        onKeyUp={handleKeyUp}
      />
    </label>
  );
}
