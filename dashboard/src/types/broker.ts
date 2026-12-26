

export interface CTraderAccountView {
  connected: boolean;
  mode: string;
  account_id: string | null;
  balance: string | null;
  equity: string | null;
  currency: string | null;
  open_positions: number;
  error: string | null;
}
