'use client';

import { DashboardLayout } from '../dashboard-layout';
import { useState, useEffect, useCallback } from 'react';
import { api } from '@/lib/api';
import { KYCGuard } from '@/components/user/KYCGuard';
import { useAuthContext } from '@/context/AuthContext';

interface WithdrawableAsset {
  name: string;
  symbol: string;
  balance: number;
  usdPrice: number;
  feeRate: number;
}

interface WithdrawalEligibility {
  eligible: boolean;
  total_deposited: number;
  required_deposit: number;
  remaining_deposit: number;
}

const SUPPORTED_PAYOUT_ASSETS: Array<{ symbol: string; name: string }> = [
  { symbol: 'USDT', name: 'Tether' },
  { symbol: 'BTC', name: 'Bitcoin' },
  { symbol: 'ETH', name: 'Ethereum' },
  { symbol: 'USDC', name: 'USD Coin' },
  { symbol: 'SOL', name: 'Solana' },
  { symbol: 'BNB', name: 'BNB' },
  { symbol: 'TRX', name: 'TRON' },
  { symbol: 'LTC', name: 'Litecoin' },
  { symbol: 'XRP', name: 'XRP' },
  { symbol: 'USD', name: 'US Dollar' },
];

const FALLBACK_PRICES: Record<string, number> = {
  USD: 1,
  USDT: 1,
  USDC: 1,
  DAI: 1,
  BUSD: 1,
  BTC: 95000,
  ETH: 3500,
  SOL: 200,
  BNB: 600,
  TRX: 0.2,
  LTC: 100,
  XRP: 2,
};

const NETWORK_OPTIONS: Record<string, string[]> = {
  USDT: ['TRC20', 'ERC20', 'BEP20', 'SOLANA'],
  BTC: ['BITCOIN'],
  ETH: ['ERC20'],
  USDC: ['ERC20', 'TRC20', 'BEP20', 'SOLANA'],
  SOL: ['SOLANA'],
  BNB: ['BEP20'],
  TRX: ['TRON'],
  LTC: ['LITECOIN'],
  XRP: ['RIPPLE'],
  USD: ['USDT (TRC20)', 'USDT (ERC20)', 'USDT (BEP20)', 'BITCOIN'],
  BCH: ['BCH_MAINNET'],
};

function getNetworksForAsset(symbol: string): string[] {
  return NETWORK_OPTIONS[symbol.toUpperCase()] || ['ERC20', 'TRC20', 'BEP20'];
}

function validateWalletAddress(network: string, rawAddress: string): string | null {
  const addr = rawAddress.trim();
  if (!addr) return null;
  const net = (network || '').toUpperCase().trim();

  const isTrc20 = /^T[1-9A-HJ-NP-Za-km-z]{33}$/.test(addr);
  const isEvm = /^0x[a-fA-F0-9]{40}$/.test(addr);
  const isBtc = /^(1[a-km-zA-HJ-NP-Z1-9]{25,34}|3[a-km-zA-HJ-NP-Z1-9]{25,34}|bc1[a-zA-HJ-NP-Z0-9]{25,62})$/.test(addr);
  const isSol = /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(addr) && !addr.startsWith('0x');
  const isLtc = /^([LM3][a-km-zA-HJ-NP-Z1-9]{26,33}|ltc1[a-z0-9]{39,59})$/.test(addr);
  const isXrp = /^r[1-9A-HJ-NP-Za-km-z]{24,34}$/.test(addr);

  const hint = () => {
    if (isEvm) return 'That looks like an ERC20/BEP20 (0x...) address';
    if (isTrc20) return 'That looks like a TRC20/TRON (T...) address';
    if (isBtc) return 'That looks like a Bitcoin address';
    if (isXrp) return 'That looks like an XRP (r...) address';
    return 'Invalid wallet address format';
  };

  if (net.includes('TRC20') || net === 'TRON') {
    if (!isTrc20) {
      return `${hint()}, not a TRC20/TRON address. TRC20/TRON addresses must start with 'T' and be 34 characters long.`;
    }
  } else if (net.includes('ERC20') || net.includes('BEP20') || net === 'ETHEREUM') {
    if (!isEvm) {
      return `${hint()}, not an ${net} address. ${net} addresses must start with '0x' followed by 40 hex characters.`;
    }
  } else if (net.includes('BITCOIN') || net === 'BTC') {
    if (!isBtc) {
      return `${hint()}, not a Bitcoin address. Bitcoin addresses start with '1', '3', or 'bc1'.`;
    }
  } else if (net.includes('SOLANA') || net === 'SOL') {
    if (!isSol) {
      return `${hint()}, not a Solana address. Solana addresses are 32–44 Base58 characters.`;
    }
  } else if (net.includes('LITECOIN') || net === 'LTC') {
    if (!isLtc) {
      return `${hint()}, not a Litecoin address. LTC addresses start with 'L', 'M', '3', or 'ltc1'.`;
    }
  } else if (net.includes('RIPPLE') || net === 'XRP') {
    if (!isXrp) {
      return `${hint()}, not an XRP address. XRP addresses start with 'r' and are 25–35 characters long.`;
    }
  }
  return null;
}

export default function WithdrawPage() {
  const [selectedAsset, setSelectedAsset] = useState('USDT');
  const [selectedNetwork, setSelectedNetwork] = useState('TRC20');
  const [amount, setAmount] = useState('');
  const [address, setAddress] = useState('');
  const [twoFACode, setTwoFACode] = useState('');
  const [assets, setAssets] = useState<WithdrawableAsset[]>([]);
  const [eligibility, setEligibility] = useState<WithdrawalEligibility | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const { user, refreshUser } = useAuthContext();

  const loadHoldings = useCallback(async () => {
    if (!user?.id) return;
    setLoading(true);
    try {
      const [assetsRes, eligRes, pricesRes]: [any, any, any] = await Promise.all([
        api.get(`/funds/assets?userId=${encodeURIComponent(user.id)}`),
        api.get('/withdrawals/eligibility').catch(() => null),
        api.get('/markets/prices').catch(() => []),
      ]);
      if (eligRes) {
        setEligibility(eligRes?.data ?? eligRes);
      }
      const rawAssets: any[] = assetsRes?.assets || assetsRes?.data?.assets || [];
      const priceMap: Record<string, number> = { ...FALLBACK_PRICES };
      const priceList = Array.isArray(pricesRes) ? pricesRes : (pricesRes?.data || []);
      for (const p of priceList) {
        if (p?.symbol && Number(p?.current_price) > 0) {
          priceMap[String(p.symbol).toUpperCase()] = Number(p.current_price);
        }
      }

      const usdEntry = rawAssets.find((a: any) => String(a.symbol).toUpperCase() === 'USD');
      const usdAvailable = Number(usdEntry?.available ?? 0);

      const directMap = new Map<string, { name: string; balance: number }>();
      for (const a of rawAssets) {
        const sym = String(a.symbol).toUpperCase();
        const avail = Number(a.available ?? 0);
        if (avail > 0) {
          directMap.set(sym, { name: a.name || sym, balance: avail });
        }
      }

      const formattedAssets: WithdrawableAsset[] = [];
      const seen = new Set<string>();

      for (const item of SUPPORTED_PAYOUT_ASSETS) {
        const sym = item.symbol;
        const unitPrice = priceMap[sym] || 1;
        const directBal = directMap.get(sym)?.balance ?? 0;
        const convertibleBal = usdAvailable > 0 && unitPrice > 0 ? usdAvailable / unitPrice : 0;
        const bal = sym === 'USD' ? usdAvailable : (directBal > 0 ? directBal : convertibleBal);
        if (bal > 0) {
          formattedAssets.push({
            name: item.name,
            symbol: sym,
            balance: bal,
            usdPrice: unitPrice,
            feeRate: 0.001,
          });
          seen.add(sym);
        }
      }

      // Include any extra positive UserAssets not in SUPPORTED_PAYOUT_ASSETS
      for (const [sym, info] of directMap.entries()) {
        if (!seen.has(sym) && info.balance > 0) {
          formattedAssets.push({
            name: info.name,
            symbol: sym,
            balance: info.balance,
            usdPrice: priceMap[sym] || 1,
            feeRate: 0.001,
          });
        }
      }

      setAssets(formattedAssets);
      if (formattedAssets.length > 0) {
        setSelectedAsset((prev) => {
          const exists = formattedAssets.some((a) => a.symbol === prev);
          const nextSymbol = exists ? prev : formattedAssets[0].symbol;
          const nets = getNetworksForAsset(nextSymbol);
          setSelectedNetwork((currNet) => (nets.includes(currNet) ? currNet : nets[0]));
          return nextSymbol;
        });
      }
    } catch (err) {
      console.error('Failed to load withdrawable assets:', err);
    } finally {
      setLoading(false);
    }
  }, [user?.id]);

  useEffect(() => {
    if (user?.two_fa_enabled && user?.id) {
      loadHoldings();
    } else if (user) {
      setLoading(false);
    }
  }, [user, loadHoldings]);

  const currentAsset = assets.find((a) => a.symbol === selectedAsset) || assets[0] || null;
  const availableNetworks = currentAsset ? getNetworksForAsset(currentAsset.symbol) : ['ERC20'];

  const handleAssetChange = (symbol: string) => {
    setSelectedAsset(symbol);
    const nets = getNetworksForAsset(symbol);
    setSelectedNetwork(nets[0]);
    setError(null);
    setSuccessMessage(null);
  };

  const parsedAmount = Number.parseFloat(amount);
  const validAmount = Number.isFinite(parsedAmount) && parsedAmount > 0 ? parsedAmount : 0;
  const feeAmount = currentAsset ? validAmount * currentAsset.feeRate : 0;
  const netAmount = Math.max(0, validAmount - feeAmount);
  const usdEquivalent = currentAsset ? validAmount * currentAsset.usdPrice : 0;
  const addressError = validateWalletAddress(selectedNetwork, address);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMessage(null);

    if (!currentAsset) return;
    if (!address.trim()) {
      setError('Please enter a valid recipient address.');
      return;
    }
    if (addressError) {
      setError(addressError);
      return;
    }
    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0) {
      setError('Please enter a valid withdrawal amount.');
      return;
    }
    if (parsedAmount > currentAsset.balance) {
      setError('Amount exceeds your available balance.');
      return;
    }
    if (twoFACode.trim().length < 6) {
      setError('Please enter the 6-digit 2FA verification code from your authenticator app.');
      return;
    }

    setSubmitting(true);
    try {
      await api.post('/withdrawals/request', {
        asset_symbol: currentAsset.symbol,
        amount: parsedAmount,
        destination_address: address.trim(),
        blockchain_network: selectedNetwork,
        two_fa_code: twoFACode.trim(),
      });

      setSuccessMessage('Withdrawal submitted! Please check your email and click the confirmation link to complete processing.');
      setAmount('');
      setAddress('');
      setTwoFACode('');
      await Promise.all([loadHoldings(), refreshUser()]);
    } catch (err: any) {
      setError(err?.response?.data?.detail || err?.message || 'Withdrawal request failed. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  const renderContent = () => {
    if (loading) {
      return (
        <div className="flex items-center justify-center min-h-[60vh]">
          <i className="pi pi-spin pi-spinner text-4xl text-color-primary"></i>
        </div>
      );
    }

    if (!user?.two_fa_enabled) {
      return (
        <div className="max-w-2xl mx-auto p-8 text-center mt-12">
          <div className="bg-bg-secondary border border-color-border p-8 rounded-3xl">
            <div className="w-16 h-16 rounded-full bg-color-warning/20 flex items-center justify-center mx-auto mb-6">
              <i className="pi pi-shield text-2xl text-color-warning"></i>
            </div>
            <h2 className="text-xl font-bold text-text-primary mb-3">Two-Factor Authentication Required</h2>
            <p className="text-text-tertiary mb-6">
              You must enable 2FA on your account before you can request withdrawals. This is required for your security.
            </p>
            <button
              onClick={() => globalThis.location.href = '/settings?tab=Security'}
              className="bg-color-primary hover:bg-color-primary-hover text-black px-6 py-3 rounded-xl font-bold text-sm transition"
            >
              Enable 2FA
            </button>
          </div>
        </div>
      );
    }

    if (eligibility && !eligibility.eligible) {
      const pct = Math.min(100, Math.round((eligibility.total_deposited / eligibility.required_deposit) * 100));
      return (
        <div className="max-w-2xl mx-auto p-8 text-center mt-12">
          <div className="bg-bg-secondary border border-color-border p-8 rounded-3xl">
            <div className="w-16 h-16 rounded-full bg-color-warning/20 flex items-center justify-center mx-auto mb-6">
              <i className="pi pi-lock text-2xl text-color-warning"></i>
            </div>
            <h2 className="text-xl font-bold text-text-primary mb-3">Minimum Deposit Required to Withdraw</h2>
            <p className="text-text-tertiary mb-6 leading-relaxed">
              You have not reached the minimum total deposit of{' '}
              <span className="text-text-primary font-bold">${eligibility.required_deposit.toFixed(2)}</span>{' '}
              required to enable withdrawals (daily earnings and mining returns do not count toward this requirement).
            </p>
            <div className="bg-bg-tertiary border border-color-border rounded-2xl p-4 mb-6 text-left space-y-2">
              <div className="flex justify-between text-xs">
                <span className="text-text-secondary font-medium">Confirmed Deposits</span>
                <span className="font-mono font-bold text-color-primary">
                  ${eligibility.total_deposited.toFixed(2)} / ${eligibility.required_deposit.toFixed(2)}
                </span>
              </div>
              <div className="w-full h-2 bg-bg-secondary rounded-full overflow-hidden">
                <div className="h-full bg-color-primary transition-all" style={{ width: `${pct}%` }} />
              </div>
              <p className="text-[11px] text-text-tertiary">
                Deposit <span className="text-text-primary font-semibold">${eligibility.remaining_deposit.toFixed(2)}</span> more to unlock withdrawals.
              </p>
            </div>
            <button
              onClick={() => globalThis.location.href = '/deposit'}
              className="bg-color-primary hover:bg-color-primary-hover text-black px-6 py-3 rounded-xl font-bold text-sm transition"
            >
              Deposit Funds
            </button>
          </div>
        </div>
      );
    }

    if (!currentAsset) {
      return (
        <div className="max-w-2xl mx-auto p-8 text-center mt-12">
          <div className="bg-bg-secondary border border-color-border p-8 rounded-3xl">
            <div className="w-16 h-16 rounded-full bg-bg-tertiary flex items-center justify-center mx-auto mb-6">
              <i className="pi pi-wallet text-2xl text-text-tertiary"></i>
            </div>
            <h2 className="text-xl font-bold text-text-primary mb-3">No Assets Available</h2>
            <p className="text-text-tertiary mb-6">
              You don't have any assets available for withdrawal. Deposit funds to your account to enable withdrawals.
            </p>
            <button
              onClick={() => globalThis.location.href = '/deposit'}
              className="bg-color-primary hover:bg-color-primary-hover text-black px-6 py-3 rounded-xl font-bold text-sm transition"
            >
              Deposit Funds
            </button>
          </div>
        </div>
      );
    }

    return (
      <div className="p-4 md:p-8 max-w-4xl mx-auto">
        <header className="mb-8">
          <h1 className="text-3xl font-bold text-text-primary">Withdraw Assets</h1>
          <p className="text-text-secondary">Send cryptocurrency to an external wallet</p>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-5 gap-8">
          {/* Form */}
          <form onSubmit={handleSubmit} className="lg:col-span-3 space-y-6">
            {error && (
              <div className="bg-color-danger/10 border border-color-danger/30 text-color-danger px-4 py-3 rounded-lg text-sm">
                {error}
              </div>
            )}

            {successMessage && (
              <div className="bg-color-success/10 border border-color-success/30 text-color-success px-4 py-3 rounded-lg text-sm">
                {successMessage}
              </div>
            )}

            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg space-y-4">
              <div>
                <label htmlFor="withdraw-currency" className="block text-sm font-medium text-text-secondary mb-2">Currency</label>
                <div className="relative">
                  <select
                    id="withdraw-currency"
                    value={selectedAsset}
                    onChange={(e) => handleAssetChange(e.target.value)}
                    className="w-full bg-bg-tertiary border border-color-border rounded px-4 py-3 focus:border-color-primary appearance-none cursor-pointer text-text-primary"
                  >
                    {assets.map((a) => (
                      <option key={a.symbol} value={a.symbol}>
                        {a.name} ({a.symbol}) — {a.balance.toLocaleString(undefined, { maximumFractionDigits: 6 })} available
                      </option>
                    ))}
                  </select>
                  <i className="pi pi-chevron-down absolute right-4 top-4 text-text-tertiary pointer-events-none"></i>
                </div>
              </div>

              <div>
                <label htmlFor="withdraw-network" className="block text-sm font-medium text-text-secondary mb-2">Network</label>
                <div className="relative">
                  <select
                    id="withdraw-network"
                    value={selectedNetwork}
                    onChange={(e) => setSelectedNetwork(e.target.value)}
                    className="w-full bg-bg-tertiary border border-color-border rounded px-4 py-3 focus:border-color-primary appearance-none cursor-pointer text-text-primary"
                  >
                    {availableNetworks.map((net) => (
                      <option key={net} value={net}>{net}</option>
                    ))}
                  </select>
                  <i className="pi pi-chevron-down absolute right-4 top-4 text-text-tertiary pointer-events-none"></i>
                </div>
              </div>
            </div>

            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg">
              <div className="flex justify-between items-center mb-3">
                <label htmlFor="withdraw-address" className="text-sm font-medium text-text-secondary">Recipient Address</label>
                <span className="text-xs text-color-primary flex items-center gap-1">
                  <i className="pi pi-shield"></i> {selectedNetwork}
                </span>
              </div>
              <input
                id="withdraw-address"
                type="text"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder={`Paste your ${selectedNetwork} destination address`}
                className={`w-full bg-bg-tertiary border rounded px-4 py-3 focus:outline-none transition text-text-primary ${
                  addressError ? 'border-color-danger focus:border-color-danger' : 'border-color-border focus:border-color-primary'
                }`}
                required
              />
              {addressError && (
                <p className="mt-2 text-xs text-color-danger font-medium flex items-center gap-1.5">
                  <i className="pi pi-exclamation-triangle text-[11px]"></i>
                  <span>{addressError}</span>
                </p>
              )}
            </div>

            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg">
              <div className="flex justify-between mb-3 text-sm">
                <label htmlFor="withdraw-amount" className="font-medium text-text-secondary">Amount</label>
                <span className="text-text-tertiary">
                  Available:{' '}
                  <span className="text-text-secondary font-mono">
                    {currentAsset.balance.toLocaleString(undefined, { maximumFractionDigits: 6 })} {currentAsset.symbol}
                  </span>
                </span>
              </div>
              <div className="relative">
                <input
                  id="withdraw-amount"
                  type="number"
                  step="any"
                  min="0"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder="0.00"
                  className="w-full bg-bg-tertiary border border-color-border rounded px-4 py-3 pr-20 focus:outline-none focus:border-color-primary transition text-text-primary"
                  required
                />
                <div className="absolute right-4 top-2 text-xs flex flex-col items-end">
                  <button
                    type="button"
                    onClick={() => currentAsset && setAmount(Number(currentAsset.balance.toFixed(6)).toString())}
                    className="text-color-primary hover:text-color-primary-hover font-bold mb-0.5"
                  >
                    MAX
                  </button>
                  <span className="text-text-tertiary font-bold">{currentAsset.symbol}</span>
                </div>
              </div>
              {validAmount > 0 && currentAsset.symbol !== 'USD' && (
                <p className="mt-2 text-xs text-text-tertiary font-mono">
                  ≈ ${usdEquivalent.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USD
                </p>
              )}
            </div>

            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg">
              <div className="flex justify-between items-center mb-3">
                <label htmlFor="withdraw-2fa" className="text-sm font-medium text-text-secondary">2FA Verification Code</label>
                <span className="text-xs text-text-tertiary">Authenticator App</span>
              </div>
              <input
                id="withdraw-2fa"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                value={twoFACode}
                onChange={(e) => setTwoFACode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                placeholder="Enter 6-digit code"
                className="w-full bg-bg-tertiary border border-color-border rounded px-4 py-3 font-mono tracking-[0.4em] text-center text-lg focus:outline-none focus:border-color-primary transition text-text-primary"
                required
              />
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="w-full bg-color-primary hover:bg-color-primary-hover disabled:opacity-60 text-black py-4 rounded-lg font-bold text-lg transition shadow-lg shadow-color-primary/10 active:scale-95"
            >
              {submitting ? 'Submitting Request...' : 'Request Withdrawal'}
            </button>
          </form>

          {/* Details & Help */}
          <div className="lg:col-span-2 space-y-6">
            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg">
              <h3 className="text-text-primary font-bold mb-4 uppercase text-xs tracking-widest">Quick Summary</h3>
              <div className="space-y-4">
                <div className="flex justify-between text-sm">
                  <span className="text-text-secondary text-xs">Processing Fee (0.1%)</span>
                  <span className="font-mono text-text-primary">
                    {feeAmount.toLocaleString(undefined, { maximumFractionDigits: 6 })} {currentAsset.symbol}
                  </span>
                </div>
                <div className="flex justify-between text-sm">
                  <span className="text-text-secondary text-xs">Net Amount</span>
                  <span className="font-mono text-color-primary font-bold">
                    {netAmount.toLocaleString(undefined, { maximumFractionDigits: 6 })} {currentAsset.symbol}
                  </span>
                </div>
                <div className="pt-4 border-t border-color-border">
                  <p className="text-[10px] text-text-tertiary uppercase mb-2 font-bold">Security Status</p>
                  <div className="flex items-center gap-2 text-color-success text-xs">
                    <i className="pi pi-shield"></i>
                    <span>2FA Enabled & Verified</span>
                  </div>
                </div>
              </div>
            </div>

            <div className="bg-bg-secondary border border-color-border p-6 rounded-lg">
              <h3 className="text-text-primary font-bold mb-3 flex items-center gap-2">
                <i className="pi pi-info-circle"></i> Please Note
              </h3>
              <ul className="text-xs text-text-secondary space-y-3 list-disc pl-4 leading-relaxed">
                <li>Withdrawals are processed within 1-24 hours depending on network congestion.</li>
                <li>Ensure the recipient address and network match. Transfers are irreversible.</li>
                <li>After submitting, confirm the withdrawal link sent to your email address.</li>
                <li>Using a wrong network will result in permanent loss of funds.</li>
              </ul>
            </div>
          </div>
        </div>
      </div>
    );
  };

  return (
    <DashboardLayout>
      <KYCGuard>
        {renderContent()}
      </KYCGuard>
    </DashboardLayout>
  );
}
