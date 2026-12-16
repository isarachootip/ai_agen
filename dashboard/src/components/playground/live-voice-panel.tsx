"use client";

import { useEffect, useRef, useState } from "react";
import { Mic, MicOff, PhoneCall, PhoneOff, Search, Send } from "lucide-react";
import { API_BASE_URL } from "@/lib/api";
import { getAccessToken } from "@/lib/auth";
import { LiveAudioController } from "@/lib/live-audio";
import { LiveVoiceCaptions, type LiveCaption } from "@/components/playground/live-voice-captions";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

interface WsServerMessage {
  type: string;
  data?: string;
  sample_rate?: number;
  role?: "customer" | "bot";
  text?: string;
  final?: boolean;
  tool?: string;
  status?: string;
  message?: string;
  provider?: string;
  voice_name?: string;
}

export function LiveVoicePanel() {
  const [connected, setConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [muted, setMuted] = useState(false);
  const [statusText, setStatusText] = useState("พร้อมทดลองโทรคุยเสียงสดกับ AI บอทของร้าน");
  const [providerInfo, setProviderInfo] = useState<string | null>(null);
  const [searchingTool, setSearchingTool] = useState(false);
  const [captions, setCaptions] = useState<LiveCaption[]>([]);
  const [textInput, setTextInput] = useState("");
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const audioRef = useRef<LiveAudioController | null>(null);

  const hangup = () => {
    audioRef.current?.stop();
    audioRef.current = null;
    if (wsRef.current) {
      try { wsRef.current.send(JSON.stringify({ type: "close" })); } catch { /* noop */ }
      wsRef.current.close();
      wsRef.current = null;
    }
    setConnected(false);
    setConnecting(false);
    setMuted(false);
    setSearchingTool(false);
    setStatusText("วางสายแล้ว — กดเริ่มโทรใหม่ได้ทุกเมื่อ");
  };

  useEffect(() => () => { audioRef.current?.stop(); wsRef.current?.close(); }, []);

  const startCall = () => {
    const token = getAccessToken();
    if (!token) { setError("กรุณาเข้าสู่ระบบก่อนเริ่มสายเสียง"); return; }
    setError(null);
    setConnecting(true);
    setCaptions([]);
    setStatusText("กำลังเชื่อมต่อระบบเสียง Real-time...");

    const wsBase = API_BASE_URL.replace(/^http/i, "ws");
    const ws = new WebSocket(`${wsBase}/playground/live?token=${encodeURIComponent(token)}`);
    wsRef.current = ws;
    const controller = new LiveAudioController();
    audioRef.current = controller;

    ws.onopen = () => {
      void controller
        .startMic((b64) => {
          if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "audio", data: b64 }));
        })
        .catch(() => setError("ไม่สามารถเข้าถึงไมโครโฟนได้ (ยังสามารถพิมพ์ทดสอบในช่องด้านล่างแทนได้)"));
    };

    ws.onmessage = (ev: MessageEvent<string>) => {
      const msg = JSON.parse(ev.data) as WsServerMessage;
      if (msg.type === "session_ready") {
        setConnecting(false);
        setConnected(true);
        setProviderInfo(`${msg.provider || "live"} • ${msg.voice_name || "Kore"}`);
        setStatusText("เชื่อมต่อแล้ว — พูดใส่ไมค์เพื่อสอบถามข้อมูลร้านได้เลย");
      } else if (msg.type === "audio" && msg.data) {
        controller.playPcmChunk(msg.data, msg.sample_rate || 24000);
      } else if (msg.type === "interrupted") {
        controller.interrupt();
      } else if (msg.type === "tool_status") {
        setSearchingTool(msg.status === "searching");
      } else if (msg.type === "transcript" && msg.text && msg.final) {
        setCaptions((prev) => [
          ...prev,
          { id: `${Date.now()}-${Math.random()}`, role: msg.role || "bot", text: msg.text || "" },
        ]);
      } else if (msg.type === "handoff") {
        setCaptions((prev) => [
          ...prev,
          { id: `${Date.now()}-h`, role: "system", text: `ส่งต่อแอดมิน (Handoff): ${msg.message || ""}` },
        ]);
      } else if (msg.type === "error") {
        setError(msg.message || "เกิดข้อผิดพลาดในการเชื่อมต่อเสียง");
      }
    };

    ws.onerror = () => { setError("ไม่สามารถเชื่อมต่อ WebSocket ได้ กรุณาตรวจสอบว่า Backend ทำงานอยู่"); hangup(); };
    ws.onclose = () => { audioRef.current?.stop(); setConnected(false); setConnecting(false); };
  };

  const toggleMute = () => {
    const next = !muted;
    setMuted(next);
    audioRef.current?.setMuted(next);
  };

  const handleSendText = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = textInput.trim();
    if (!cleaned || !wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;
    setTextInput("");
    wsRef.current.send(JSON.stringify({ type: "text", text: cleaned }));
  };

  return (
    <Card className="flex min-h-[420px] flex-col">
      <CardContent className="flex flex-1 flex-col gap-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl bg-slate-900 p-4 text-white">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold">
              <span>{statusText}</span>
              {searchingTool ? (
                <Badge tone="warning">
                  <Search className="mr-1 h-3 w-3" /> กำลังค้นคลังความรู้...
                </Badge>
              ) : null}
            </div>
            {providerInfo ? <div className="text-xs text-slate-400">{providerInfo}</div> : null}
          </div>
          <div className="flex items-center gap-2">
            {!connected ? (
              <Button onClick={startCall} disabled={connecting}>
                <PhoneCall className="h-4 w-4" />
                <span>{connecting ? "กำลังเชื่อมต่อ..." : "เริ่มโทรคุยสด"}</span>
              </Button>
            ) : (
              <>
                <Button variant="outline" onClick={toggleMute}>
                  {muted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  <span>{muted ? "เปิดไมค์" : "ปิดไมค์"}</span>
                </Button>
                <Button variant="danger" onClick={hangup}>
                  <PhoneOff className="h-4 w-4" />
                  <span>วางสาย</span>
                </Button>
              </>
            )}
          </div>
        </div>

        <LiveVoiceCaptions captions={captions} />

        {connected ? (
          <form onSubmit={handleSendText} className="flex gap-2">
            <Input
              placeholder="พิมพ์ข้อความทดสอบเข้าสายเสียง (ถ้าไม่สะดวกใช้ไมค์)..."
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
            />
            <Button type="submit" disabled={!textInput.trim()}>
              <Send className="h-4 w-4" />
              <span>ส่งเข้าสาย</span>
            </Button>
          </form>
        ) : null}

        {error ? (
          <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
