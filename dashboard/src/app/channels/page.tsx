"use client";

import { useCallback, useEffect, useState } from "react";
import { apiFetch, ApiError } from "@/lib/api";
import type { ChannelItem, ChannelTestResponse } from "@/lib/types";
import { ChannelCard } from "@/components/channels/channel-card";
import { ChannelConnectForm } from "@/components/channels/channel-connect-form";
import { VoiceSessionsCard } from "@/components/channels/voice-sessions-card";
import { DashboardShell } from "@/components/layout/dashboard-shell";
import { Card, CardContent } from "@/components/ui/card";

function ChannelsContent() {
  const [channels, setChannels] = useState<ChannelItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, ChannelTestResponse>>({});

  const loadChannels = useCallback(async () => {
    try {
      const res = await apiFetch<{ items: ChannelItem[] }>("/channels");
      setChannels(res.items);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "โหลดช่องทางไม่สำเร็จ");
    }
  }, []);

  useEffect(() => {
    void loadChannels();
  }, [loadChannels]);

  const handleCopy = async (id: string, value: string) => {
    await navigator.clipboard.writeText(value);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 2000);
  };

  const handleTest = async (id: string) => {
    setError(null);
    try {
      const res = await apiFetch<ChannelTestResponse>(`/channels/${id}/test`, { method: "POST" });
      setTestResults((prev) => ({ ...prev, [id]: res }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ทดสอบการเชื่อมต่อไม่สำเร็จ");
    }
  };

  const handleDelete = async (id: string) => {
    await apiFetch<void>(`/channels/${id}`, { method: "DELETE" });
    await loadChannels();
  };

  return (
    <div className="space-y-6">
      <ChannelConnectForm onCreated={loadChannels} onError={setError} />

      {error ? (
        <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      ) : null}

      <div className="space-y-3">
        {channels.map((ch) => (
          <ChannelCard
            key={ch.id}
            channel={ch}
            copied={copiedId === ch.id}
            testResult={testResults[ch.id]}
            onCopy={(id, text) => void handleCopy(id, text)}
            onTest={(id) => void handleTest(id)}
            onDelete={(id) => void handleDelete(id)}
          />
        ))}
        {channels.length === 0 ? (
          <Card>
            <CardContent className="text-sm text-slate-500">
              ยังไม่มีช่องทางที่เชื่อมต่อไว้ เลือก LINE OA, Facebook, Instagram, Web Widget หรือ Phone/SIP ด้านบนได้เลย
            </CardContent>
          </Card>
        ) : null}
      </div>

      <VoiceSessionsCard />
    </div>
  );
}

export default function ChannelsPage() {
  return (
    <DashboardShell
      title="ช่องทางแชทและโทรศัพท์ (Channels)"
      subtitle="เชื่อมต่อ LINE OA, Facebook, Instagram, Web Widget และสายโทรศัพท์ Phone / SIP (Twilio)"
    >
      {() => <ChannelsContent />}
    </DashboardShell>
  );
}
