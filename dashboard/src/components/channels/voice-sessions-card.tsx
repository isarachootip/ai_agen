"use client";

import { useEffect, useState } from "react";
import { PhoneCall } from "lucide-react";
import { apiFetch } from "@/lib/api";
import type { VoiceSessionItem } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const SOURCE_LABELS: Record<string, string> = {
  phone: "Phone / SIP",
  web_live: "Web Live",
  playground_live: "Playground",
};

export function VoiceSessionsCard() {
  const [sessions, setSessions] = useState<VoiceSessionItem[]>([]);

  useEffect(() => {
    apiFetch<{ items: VoiceSessionItem[] }>("/voice/sessions?limit=20")
      .then((res) => setSessions(res.items))
      .catch(() => {
        // Non-fatal if caller has agent role or no voice sessions yet.
      });
  }, []);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <PhoneCall className="h-4 w-4 text-teal-700" />
          <span>ประวัติสายสนทนาเสียงล่าสุด (Voice Sessions)</span>
        </CardTitle>
      </CardHeader>
      <CardContent>
        {sessions.length === 0 ? (
          <div className="text-sm text-slate-500">ยังไม่มีประวัติสายสนทนาเสียงในระบบ</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-slate-500">
                  <th className="py-2 pr-3">ช่องทาง</th>
                  <th className="py-2 pr-3">ผู้โทร / รหัสผู้เยี่ยมชม</th>
                  <th className="py-2 pr-3">ระยะเวลา</th>
                  <th className="py-2 pr-3">รอบสนทนา</th>
                  <th className="py-2 pr-3">สถานะ</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {sessions.map((s) => (
                  <tr key={s.id}>
                    <td className="py-2 pr-3">
                      <Badge tone="info">{SOURCE_LABELS[s.source] || s.source}</Badge>
                    </td>
                    <td className="py-2 pr-3 font-mono text-slate-700">
                      {s.external_caller_id || "-"}
                    </td>
                    <td className="py-2 pr-3 text-slate-700">{s.duration_seconds} วินาที</td>
                    <td className="py-2 pr-3 text-slate-700">{s.turn_count} เทิร์น</td>
                    <td className="py-2 pr-3">
                      <Badge
                        tone={
                          s.handoff_triggered
                            ? "warning"
                            : s.status === "failed"
                              ? "danger"
                              : "success"
                        }
                      >
                        {s.handoff_triggered ? "โอนสาย / ส่งต่อแอดมิน" : s.status}
                      </Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
