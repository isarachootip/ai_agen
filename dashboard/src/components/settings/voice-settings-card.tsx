"use client";

import { Mic } from "lucide-react";
import type { BotSettings } from "@/lib/types";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

const VOICE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "Kore", label: "Kore — เสียงหญิงสุภาพ (Gemini ค่าเริ่มต้น)" },
  { value: "Aoede", label: "Aoede — เสียงหญิงสดใส เป็นกันเอง (Gemini)" },
  { value: "Leda", label: "Leda — เสียงหญิงนุ่มนวล (Gemini)" },
  { value: "Puck", label: "Puck — เสียงชายเป็นกันเอง (Gemini)" },
  { value: "Charon", label: "Charon — เสียงชายสุขุม (Gemini)" },
  { value: "nova", label: "nova — เสียงหญิงธรรมชาติ (OpenAI)" },
  { value: "alloy", label: "alloy — เสียงกลาง (OpenAI)" },
  { value: "shimmer", label: "shimmer — เสียงหญิงนุ่ม (OpenAI)" },
];

interface VoiceSettingsCardProps {
  form: BotSettings;
  onChange: (next: BotSettings) => void;
}

export function VoiceSettingsCard({ form, onChange }: VoiceSettingsCardProps) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Mic className="h-4 w-4 text-teal-700" />
          <span>การตอบกลับด้วยเสียง (Voice Note)</span>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <label className="flex items-start gap-2.5 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-1"
            checked={form.voice_reply_enabled}
            onChange={(e) => onChange({ ...form, voice_reply_enabled: e.target.checked })}
          />
          <span>
            <span className="font-medium text-slate-900">
              ส่งข้อความเสียงตอบกลับคู่กับข้อความอัตโนมัติ
            </span>
            <span className="block text-xs text-slate-500">
              เมื่อลูกค้าส่งข้อความเสียงผ่าน LINE OA, Facebook, Instagram หรือ Web Widget บอทจะถอดเสียงเข้า
              RAG และสังเคราะห์เสียงตอบกลับให้ด้วย (หากปิดไว้ บอทจะถอดเสียงและตอบเป็นข้อความอย่างเดียว)
            </span>
          </span>
        </label>

        <label className="flex items-start gap-2.5 text-sm text-slate-700">
          <input
            type="checkbox"
            className="mt-1"
            checked={form.realtime_voice_enabled}
            onChange={(e) => onChange({ ...form, realtime_voice_enabled: e.target.checked })}
          />
          <span>
            <span className="font-medium text-slate-900">
              เปิดใช้งานโทรคุยเสียงสดแบบ Real-time (Live Voicebot) บน Web Widget
            </span>
            <span className="block text-xs text-slate-500">
              แสดงปุ่ม &quot;โทรสด&quot; บนหน้าต่างแชทเว็บไซต์ ลูกค้าสามารถคุยโต้ตอบเสียงสองทางแบบพูดแทรกได้
              โดย AI จะค้นฐานความรู้ร้านและส่งต่อแอดมินอัตโนมัติ
            </span>
          </span>
        </label>

        <div>
          <label className="mb-1 block text-xs font-medium text-slate-700">
            โทนเสียงของ AI (Voice Preset)
          </label>
          <select
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-teal-600 focus:outline-none disabled:bg-slate-100"
            value={form.voice_name}
            disabled={!form.voice_reply_enabled && !form.realtime_voice_enabled}
            onChange={(e) => onChange({ ...form, voice_name: e.target.value })}
          >
            {VOICE_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>
      </CardContent>
    </Card>
  );
}
