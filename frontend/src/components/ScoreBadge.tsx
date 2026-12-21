export function ScoreBadge({ score }: { score: number }) {
  // Scores are relative (percentile-based) — top subnets typically reach 55-65
  const color =
    score >= 55 ? "bg-emerald-500" :
    score >= 45 ? "bg-yellow-500" :
    "bg-gray-600";
  return (
    <span className={`inline-block px-2 py-0.5 rounded text-xs font-bold text-black ${color}`}>
      {score.toFixed(1)}
    </span>
  );
}
