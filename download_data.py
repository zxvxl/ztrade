import pandas as pd
import requests
import time
from pathlib import Path
import sys

def fetch_binance_klines(symbol="BTCUSDT", interval="15m", limit=1000, num_requests=5):
    url = "https://api.binance.com/api/v3/klines"
    frames = []
    
    end_time = int(time.time() * 1000)
    for i in range(num_requests):
        params = {
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
            "endTime": end_time
        }
        res = requests.get(url, params=params)
        data = res.json()
        if not data or not isinstance(data, list) or len(data) == 0:
            print(f"No data returned or error: {data}")
            break
            
        df = pd.DataFrame(data, columns=[
            "open_time", "open", "high", "low", "close", "volume",
            "close_time", "quote_asset_volume", "number_of_trades",
            "taker_buy_base_asset_volume", "taker_buy_quote_asset_volume", "ignore"
        ])
        frames.append(df)
        end_time = data[0][0] - 1
        print(f"Fetched chunk {i+1}/{num_requests} (ended at {pd.to_datetime(data[-1][0], unit='ms')})")
        time.sleep(0.5)
        
    if not frames:
        print("No frames fetched.")
        return
        
    df = pd.concat(frames, ignore_index=True)
    # Drop duplicates if any overlap
    df = df.drop_duplicates(subset=["open_time"])
    df = df.sort_values("open_time").reset_index(drop=True)
    
    for col in ["open_time", "close_time"]:
        df[col] = df[col].astype("int64")
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype("float64")
        
    out_dir = Path(f"data/candles/{symbol}/{interval}")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / "data.parquet"
    df.to_parquet(out_file, index=False)
    print(f"Saved {len(df)} candles for {symbol} {interval} to {out_file}")

if __name__ == "__main__":
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTCUSDT"
    interval = sys.argv[2] if len(sys.argv) > 2 else "15m"
    fetch_binance_klines(symbol, interval, num_requests=10)
