"use client";

import { Input } from "@/components/ui/input";

interface PhoneChannelFieldsProps {
  phoneNumber: string;
  accountSid: string;
  authToken: string;
  handoffPhone: string;
  onPhoneNumberChange: (v: string) => void;
  onAccountSidChange: (v: string) => void;
  onAuthTokenChange: (v: string) => void;
  onHandoffPhoneChange: (v: string) => void;
}

export function PhoneChannelFields({
  phoneNumber,
  accountSid,
  authToken,
  handoffPhone,
  onPhoneNumberChange,
  onAccountSidChange,
  onAuthTokenChange,
  onHandoffPhoneChange,
}: PhoneChannelFieldsProps) {
  return (
    <>
      <div>
        <label className="mb-1 block text-xs font-medium text-slate-700">
          เบอร์โทรศัพท์ร้าน (E.164 เช่น +6621234567)
        </label>
        <Input
          required
          placeholder="+6621234567"
          value={phoneNumber}
          onChange={(e) => onPhoneNumberChange(e.target.value)}
        />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-slate-700">
          Twilio Auth Token (ใช้ตรวจ X-Twilio-Signature)
        </label>
        <Input
          required
          type="password"
          placeholder="Auth Token จาก Twilio Console"
          value={authToken}
          onChange={(e) => onAuthTokenChange(e.target.value)}
        />
      </div>
      <div>
        <label className="mb-1 block text-xs font-medium text-slate-700">
          Twilio Account SID (จำเป็นสำหรับโอนสายสด &lt;Dial&gt;)
        </label>
        <Input
          placeholder="ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
          value={accountSid}
          onChange={(e) => onAccountSidChange(e.target.value)}
        />
      </div>
      <div className="md:col-span-2">
        <label className="mb-1 block text-xs font-medium text-slate-700">
          เบอร์โอนสายแอดมินเมื่อเกิด Handoff (ไม่บังคับ, E.164 เช่น +66812345678)
        </label>
        <Input
          placeholder="+66812345678"
          value={handoffPhone}
          onChange={(e) => onHandoffPhoneChange(e.target.value)}
        />
      </div>
    </>
  );
}
