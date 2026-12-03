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
  feeRate: number;
}

interface WithdrawalEligibility {
  eligible: boolean;
  total_deposited: number;
  required_deposit: number;
  remaining_deposit: number;
}

const NETWORK_OPTIONS: Record<string, string[]> = {
  USD: ['USDT (TRC20)', 'USDT (ERC20)', 'USDT (BEP20)', 'BITCOIN'],
  USDT: ['TRC20', 'ERC20', 'BEP20'],
  USDC: ['ERC20', 'TRC20', 'SOLANA'],
  BTC: ['BITCOIN'],
  ETH: ['ERC20'],
  TRX: ['TRON'],
  BCH: ['BCH_MAINNET'],
};

function getNetworksForAsset(symbol: string): string[] {
  return NETWORK_OPTIONS[symbol.toUpperCase()] || ['ERC20', 'TRC20', 'BEP20'];
}

export default function WithdrawPage() {
  const [selectedAsset, setSelectedAsset] = useState('USD');
  const [selectedNetwork, setSelectedNetwork] = useState('USDT (TRC20)');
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
      const [assetsRes, eligRes]: [any, any] = await Promise.all([
        api.get(`/funds/assets?userId=${encodeURIComponent(user.id)}`),
        api.get('/withdrawals/eligibility').catch(() => null),
      ]);
      if (eligRes) {
        setEligibility(eligRes?.data ?? eligRes);
      }
      const rawAssets: any[] = assetsRes?.assets || assetsRes?.data?.assets || [];

      const getAssetName = (symbol: string, fallbackName?: string) => {
        const names: Record<string, string> = {
          USD: 'US Dollar',
          USDT: 'Tether',
          USDC: 'USD Coin',
          BTC: 'Bitcoin',
          ETH: 'Ethereum',
          TRX: 'TRON',
          BCH: 'Bitcoin Cash',
        };
        return names[symbol.toUpperCase()] || fallbackName || symbol;
      };

      const formattedAssets: WithdrawableAsset[] = rawAssets
        .filter((a: any) => Number(a.available ?? 0) > 0)
        .map((a: any) => ({
          name: getAssetName(a.symbol, a.name),
          symbol: String(a.symbol).toUpperCase(),
          balance: Number(a.available ?? 0),
          feeRate: 0.001,
        }));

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

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMessage(null);

    if (!currentAsset) return;
    if (!address.trim()) {
      setError('Please enter a valid recipient address.');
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
                className="w-full bg-bg-tertiary border border-color-border rounded px-4 py-3 focus:outline-none focus:border-color-primary transition text-text-primary"
                required
              />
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
                    onClick={() => currentAsset && setAmount(currentAsset.balance.toString())}
                    className="text-color-primary hover:text-color-primary-hover font-bold mb-0.5"
                  >
                    MAX
                  </button>
                  <span className="text-text-tertiary font-bold">{currentAsset.symbol}</span>
                </div>
              </div>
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
