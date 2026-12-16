"use client";

import { useState } from "react";
import { Plug } from "lucide-react";
import { apiFetch, ApiError } from "@/lib/api";
import type { ChannelItem } from "@/lib/types";
import { PhoneChannelFields } from "@/components/channels/phone-channel-fields";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

type PlatformTab = "line" | "facebook" | "instagram" | "web" | "phone";

const PLATFORM_TABS: Array<{ id: PlatformTab; label: string }> = [
  { id: "line", label: "LINE OA" },
  { id: "facebook", label: "Facebook Messenger" },
  { id: "instagram", label: "Instagram DM" },
  { id: "web", label: "Web Chat Widget" },
  { id: "phone", label: "Phone / SIP (Twilio)" },
];

interface ChannelConnectFormProps {
  onCreated: () => Promise<void>;
  onError: (msg: string | null) => void;
}

export function ChannelConnectForm({ onCreated, onError }: ChannelConnectFormProps) {
  const [platform, setPlatform] = useState<PlatformTab>("line");
  const [name, setName] = useState("");
  const [token, setToken] = useState("");
  const [secret, setSecret] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [origins, setOrigins] = useState("");
  const [accentColor, setAccentColor] = useState("#0f766e");
  const [phoneNumber, setPhoneNumber] = useState("");
  const [twilioSid, setTwilioSid] = useState("");
  const [handoffPhone, setHandoffPhone] = useState("");
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    onError(null);
    setSaving(true);
    try {
      const payload: Record<string, unknown> = { type: platform, name };
      if (platform === "line") {
        payload.channel_access_token = token;
        payload.webhook_secret = secret;
      } else if (platform === "facebook" || platform === "instagram") {
        payload.page_access_token = token;
        payload.webhook_secret = secret;
        if (verifyToken.trim()) payload.verify_token = verifyToken.trim();
      } else if (platform === "phone") {
        payload.phone_number = phoneNumber.trim();
        payload.webhook_secret = secret;
        if (twilioSid.trim()) payload.twilio_account_sid = twilioSid.trim();
        if (handoffPhone.trim()) payload.handoff_phone_number = handoffPhone.trim();
      } else {
        payload.allowed_origins = origins
          .split(",")
          .map((o) => o.trim())
          .filter(Boolean);
        payload.accent_color = accentColor;
      }
      await apiFetch<ChannelItem>("/channels", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setName(""); setToken(""); setSecret(""); setVerifyToken("");
      setOrigins(""); setPhoneNumber(""); setTwilioSid(""); setHandoffPhone("");
      await onCreated();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "เพิ่มช่องทางไม่สำเร็จ");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>เชื่อมต่อช่องทางแชทใหม่</CardTitle>
        <div className="mt-3 flex flex-wrap gap-2">
          {PLATFORM_TABS.map((tab) => (
            <Button
              key={tab.id}
              size="sm"
              variant={platform === tab.id ? "primary" : "outline"}
              onClick={() => setPlatform(tab.id)}
            >
              {tab.label}
            </Button>
          ))}
        </div>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="grid gap-4 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-700">ชื่อช่องทาง</label>
            <Input
              required
              placeholder={
                platform === "web"
                  ? "เช่น แชทหน้าเว็บร้านหลัก"
                  : `เช่น ${platform.toUpperCase()} ร้านหลัก`
              }
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </div>

          {platform === "phone" ? (
            <PhoneChannelFields
              phoneNumber={phoneNumber}
              accountSid={twilioSid}
              authToken={secret}
              handoffPhone={handoffPhone}
              onPhoneNumberChange={setPhoneNumber}
              onAccountSidChange={setTwilioSid}
              onAuthTokenChange={setSecret}
              onHandoffPhoneChange={setHandoffPhone}
            />
          ) : platform === "web" ? (
            <>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  โดเมนที่อนุญาต (คั่นด้วย , หรือเว้นว่างเพื่อเปิดทุกโดเมน)
                </label>
                <Input
                  placeholder="https://myshop.com, https://www.myshop.com"
                  value={origins}
                  onChange={(e) => setOrigins(e.target.value)}
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  สีปุ่มแชท (Hex)
                </label>
                <Input value={accentColor} onChange={(e) => setAccentColor(e.target.value)} />
              </div>
            </>
          ) : (
            <>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  {platform === "line" ? "Channel Access Token" : "Page Access Token (Meta)"}
                </label>
                <Input
                  required
                  type="password"
                  placeholder={
                    platform === "line" ? "Long-lived token จาก LINE" : "Page token จาก Meta Developers"
                  }
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  {platform === "line" ? "Channel Secret" : "Meta App Secret (ตรวจ X-Hub-Signature-256)"}
                </label>
                <Input
                  required
                  type="password"
                  placeholder="Secret สำหรับตรวจลายเซ็น Webhook"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </div>
              {platform === "facebook" || platform === "instagram" ? (
                <div className="md:col-span-3">
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Webhook Verify Token (ใส่ตอนยืนยัน Callback URL บน Meta — ถ้าเว้นว่างจะใช้ App Secret)
                  </label>
                  <Input
                    placeholder="เช่น my-meta-verify-token"
                    value={verifyToken}
                    onChange={(e) => setVerifyToken(e.target.value)}
                  />
                </div>
              ) : null}
            </>
          )}

          <div className="md:col-span-3">
            <Button type="submit" disabled={saving}>
              <Plug className="h-4 w-4" />
              <span>{saving ? "กำลังบันทึก..." : `เชื่อมต่อ ${platform.toUpperCase()}`}</span>
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
