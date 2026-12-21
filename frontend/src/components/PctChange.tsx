export function PctChange({ value }: { value: number | null }) {
  if (value == null) return <span className="text-gray-500">—</span>;
  const pos = value >= 0;
  return (
    <span className={pos ? "text-emerald-400" : "text-red-400"}>
      {pos ? "+" : ""}{value.toFixed(1)}%
    </span>
  );
}
