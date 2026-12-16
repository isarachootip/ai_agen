"use client";

export interface LiveCaption {
  id: string;
  role: "customer" | "bot" | "system";
  text: string;
}

export function LiveVoiceCaptions({ captions }: { captions: LiveCaption[] }) {
  return (
    <div className="flex-1 space-y-2.5 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-4">
      {captions.length === 0 ? (
        <div className="py-12 text-center text-sm text-slate-400">
          คำบรรยายสด (Live Transcript) ของบทสนทนาเสียงจะแสดงที่นี่แบบ Real-time
        </div>
      ) : (
        captions.map((c) => (
          <div
            key={c.id}
            className={
              c.role === "customer"
                ? "flex justify-end"
                : c.role === "system"
                  ? "flex justify-center"
                  : "flex justify-start"
            }
          >
            <div
              className={
                c.role === "customer"
                  ? "max-w-[80%] rounded-2xl bg-teal-700 px-3.5 py-2 text-sm text-white"
                  : c.role === "system"
                    ? "rounded-lg bg-amber-100 px-3 py-1.5 text-xs font-medium text-amber-900"
                    : "max-w-[85%] rounded-2xl border border-slate-200 bg-white px-3.5 py-2 text-sm text-slate-900"
              }
            >
              {c.text}
            </div>
          </div>
        ))
      )}
    </div>
  );
}
