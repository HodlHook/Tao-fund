import { useState, useRef, useEffect } from "react";
import { createPortal } from "react-dom";

interface ColHeaderProps {
  label: string;
  tooltip: string;
}

export function ColHeader({ label, tooltip }: ColHeaderProps) {
  const [show, setShow] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (show && ref.current) {
      const r = ref.current.getBoundingClientRect();
      setPos({ top: r.bottom + window.scrollY + 4, left: r.left + window.scrollX });
    }
  }, [show]);

  return (
    <span
      ref={ref}
      className="relative inline-flex items-center gap-1 cursor-help select-none"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      {label}
      <span className="text-gray-600 text-[10px] leading-none">?</span>
      {show && createPortal(
        <span
          style={{ position: "absolute", top: pos.top, left: pos.left, zIndex: 9999 }}
          className="w-64 rounded-lg bg-gray-950 border border-gray-700 text-gray-200 text-xs p-2.5 shadow-2xl pointer-events-none whitespace-normal leading-relaxed"
        >
          {tooltip}
        </span>,
        document.body,
      )}
    </span>
  );
}
