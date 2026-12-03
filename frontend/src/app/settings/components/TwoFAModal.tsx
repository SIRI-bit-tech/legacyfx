'use client';

import { useState } from 'react';

interface TwoFAModalProps {
   show: boolean;
   onClose: () => void;
   setupData: {
      secret?: string;
      qr_code?: string;
      backup_codes?: string[];
   } | null;
   twoFACode: string;
   setTwoFACode: (code: string) => void;
   onEnable: () => void;
   enabling?: boolean;
}

export const TwoFAModal = ({
   show,
   onClose,
   setupData,
   twoFACode,
   setTwoFACode,
   onEnable,
   enabling = false,
}: TwoFAModalProps) => {
   const [copied, setCopied] = useState(false);

   if (!show) return null;

   const handleCopySecret = async () => {
      if (!setupData?.secret) return;
      try {
         await navigator.clipboard.writeText(setupData.secret);
         setCopied(true);
         setTimeout(() => setCopied(false), 2000);
      } catch {
         // Fallback for browsers blocking clipboard API
         const textarea = document.createElement('textarea');
         textarea.value = setupData.secret;
         document.body.appendChild(textarea);
         textarea.select();
         document.execCommand('copy');
         document.body.removeChild(textarea);
         setCopied(true);
         setTimeout(() => setCopied(false), 2000);
      }
   };

   return (
      <div className="fixed inset-0 bg-bg-primary/80 backdrop-blur-sm z-[100] flex items-center justify-center p-4">
         <div className="bg-bg-secondary border border-color-border rounded-[2rem] p-8 max-w-md w-full shadow-2xl animate-in zoom-in-95 duration-200">
            <div className="flex justify-between items-center mb-6">
               <h3 className="text-xl font-bold text-text-primary">Setup 2FA Protection</h3>
               <button
                  type="button"
                  onClick={onClose}
                  className="text-text-tertiary hover:text-text-primary transition"
                  aria-label="Close modal"
               >
                  <i className="pi pi-times"></i>
               </button>
            </div>

            <div className="space-y-6">
               <div className="bg-white p-4 rounded-2xl flex items-center justify-center shadow-inner min-h-[208px]">
                  {setupData?.qr_code ? (
                     <img src={setupData.qr_code} alt="2FA QR Code" className="w-48 h-48 object-contain" />
                  ) : (
                     <p className="text-xs text-gray-500 text-center">QR code unavailable. Use the secret key below.</p>
                  )}
               </div>

               <div className="space-y-2">
                  <p className="text-[10px] font-black uppercase text-text-tertiary tracking-widest text-center">Secret Key (Manual Entry)</p>
                  <div className="flex items-center gap-2 bg-bg-tertiary p-2 pl-3 rounded-xl border border-color-border">
                     <p className="flex-1 font-mono text-xs text-color-primary select-all break-all">
                        {setupData?.secret || 'Unavailable'}
                     </p>
                     <button
                        type="button"
                        onClick={handleCopySecret}
                        disabled={!setupData?.secret}
                        className="shrink-0 px-3 py-1.5 rounded-lg bg-bg-secondary hover:bg-color-primary hover:text-bg-primary border border-color-border text-[10px] font-black uppercase tracking-wider text-text-primary transition flex items-center gap-1.5 disabled:opacity-50"
                     >
                        <i className={`pi ${copied ? 'pi-check text-color-success' : 'pi-copy'} text-xs`}></i>
                        {copied ? 'Copied' : 'Copy'}
                     </button>
                  </div>
                  <p className="text-[10px] text-text-tertiary text-center">
                     Scan the QR code or copy the secret key manually into Google Authenticator, Authy, or another authenticator app.
                  </p>
               </div>

               <div className="space-y-1">
                  <label htmlFor="two_fa_code_input" className="text-[10px] font-black uppercase text-text-tertiary tracking-widest pl-1">
                     Verification Code
                  </label>
                  <input
                     id="two_fa_code_input"
                     type="text"
                     inputMode="numeric"
                     autoComplete="one-time-code"
                     maxLength={6}
                     value={twoFACode}
                     onChange={(e) => setTwoFACode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                     onKeyDown={(e) => {
                        if (e.key === 'Enter' && twoFACode.length === 6 && !enabling) {
                           onEnable();
                        }
                     }}
                     placeholder="000000"
                     className="w-full bg-bg-tertiary border border-color-border rounded-xl px-4 py-3 text-center text-2xl font-bold tracking-[0.5em] text-color-primary outline-none focus:border-color-primary"
                  />
               </div>

               <button
                  type="button"
                  onClick={onEnable}
                  disabled={enabling || twoFACode.trim().length < 6}
                  className="w-full bg-color-primary text-bg-primary py-4 rounded-xl font-black text-xs uppercase tracking-widest shadow-xl shadow-color-primary/20 hover:bg-color-primary/90 transition disabled:opacity-50 disabled:cursor-not-allowed"
               >
                  {enabling ? 'Verifying...' : 'Verify & Enable'}
               </button>
            </div>
         </div>
      </div>
   );
};
