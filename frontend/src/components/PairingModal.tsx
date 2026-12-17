import React, { useEffect, useState } from "react";
import { X } from "lucide-react";
import { apiFetch } from "../api";
import { PairingInfo } from "../types";

interface Props {
  open: boolean;
  onClose: () => void;
}

export const PairingModal: React.FC<Props> = ({ open, onClose }) => {
  const [info, setInfo] = useState<PairingInfo | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open) return;
    setErr("");
    apiFetch<PairingInfo>("/api/pairing")
      .then(setInfo)
      .catch((e) => setErr(e.message || "Failed to load pairing info"));
  }, [open]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <strong>Android & Mobile Remote Control</strong>
          <button className="icon-btn" onClick={onClose}>
            <X size={15} />
          </button>
        </div>

        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
          Use the <strong>Trade Bridge Android App</strong> (auto-discovers PC, auto-launches MT5
          + TradeBridge.bat when opened, and plays trading sound alerts), or scan this QR code in
          Android Chrome! Keep <strong>Start-PC-Host-Agent.bat</strong> running on PC for auto-wake.
        </p>

        {err && <div style={{ color: "#f87171", fontSize: 12.5 }}>{err}</div>}

        {info && (
          <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 10 }}>
            <img
              src={info.qr_data_url}
              alt="Android Pairing QR"
              style={{ width: 210, height: 210, borderRadius: 12, background: "#fff", padding: 8 }}
            />
            <div className="num" style={{ fontSize: 13, textAlign: "center" }}>
              {info.remote_url && (
                <div style={{ marginBottom: 4 }}>
                  <strong>Cloudflare URL:</strong> <code>{info.remote_url}</code>
                </div>
              )}
              <div>
                <strong>LAN IP / Host:</strong> <code>{info.lan_ip}</code> (Bridge:{info.port} / Gateway:{info.agent_port ?? 8766})
              </div>
              <div style={{ marginTop: 4 }}>
                <strong>Access PIN:</strong>{" "}
                <span style={{ color: "var(--cyan)", fontWeight: 800, fontSize: 16 }}>
                  {info.pin}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
