import { useCallback, useEffect, useMemo, useState } from "react";
import LiveVideoPanel from "./components/LiveVideoPanel";
import "./App.css";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "").replace(/\/$/, "");

const COLOR_HEX = {
  White: "#f8fafc",
  Black: "#1e293b",
  Grey: "#94a3b8",
  "Grey / Silver": "#94a3b8",
  Red: "#ef4444",
  Orange: "#f97316",
  Yellow: "#eab308",
  Green: "#22c55e",
  Blue: "#3b82f6",
  Purple: "#a855f7",
  Unknown: "#64748b",
};

function formatTimestamp(ts) {
  if (!ts) return "-";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  return d.toLocaleString();
}

export default function App() {
  const [summary, setSummary] = useState({
    total_vehicles: 0,
    vehicle_types: { Car: 0, Motorcycle: 0, Bus: 0, Truck: 0 },
    directions: { IN: 0, OUT: 0 },
    color_breakdown: [],
    recent_vehicles: [],
    generated_at: null,
  });
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [refreshMs, setRefreshMs] = useState(3000);
  const [typeFilter, setTypeFilter] = useState("ALL");
  const [dirFilter, setDirFilter] = useState("ALL");
  const [loading, setLoading] = useState(true);

  const fetchSummary = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/analytics/summary?limit=50`);
      if (!res.ok) {
        throw new Error(`API returned HTTP ${res.status}`);
      }
      const data = await res.json();
      setSummary(data);
      setConnected(true);
      setError("");
    } catch (err) {
      setConnected(false);
      setError(err instanceof Error ? err.message : "Failed to reach backend API");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchSummary();
  }, [fetchSummary]);

  useEffect(() => {
    if (!autoRefresh) return undefined;
    const id = setInterval(fetchSummary, refreshMs);
    return () => clearInterval(id);
  }, [autoRefresh, refreshMs, fetchSummary]);

  const totalForPct = Math.max(1, summary.total_vehicles || 0);
  const inCount = summary.directions?.IN || 0;
  const outCount = summary.directions?.OUT || 0;
  const dirTotal = Math.max(1, inCount + outCount);

  const filteredRecent = useMemo(() => {
    return (summary.recent_vehicles || []).filter((row) => {
      if (
        typeFilter !== "ALL" &&
        String(row.vehicle_type || "").toLowerCase() !== typeFilter.toLowerCase()
      ) {
        return false;
      }
      if (
        dirFilter !== "ALL" &&
        String(row.direction || "").toUpperCase() !== dirFilter
      ) {
        return false;
      }
      return true;
    });
  }, [summary.recent_vehicles, typeFilter, dirFilter]);

  const vehicleTypesList = useMemo(() => {
    const base = {
      Car: summary.vehicle_types?.Car || 0,
      Motorcycle: summary.vehicle_types?.Motorcycle || 0,
      Bus: summary.vehicle_types?.Bus || 0,
      Truck: summary.vehicle_types?.Truck || 0,
    };
    return Object.entries(base);
  }, [summary.vehicle_types]);

  return (
    <div className="dashboard">
      <header className="header">
        <div>
          <h1>Real-Time Vehicle Analytics</h1>
          <p className="subtitle">
            YOLO11n + ByteTrack (CPU) &bull; PostgreSQL <code>vehicle_analytics.vehicles</code>
          </p>
        </div>

        <div className="controls">
          <span className="status-pill">
            <span className={`dot ${connected ? "ok" : "err"}`} />
            {connected ? "API & DB Connected" : "Disconnected"}
          </span>

          <button
            type="button"
            className={`btn ${autoRefresh ? "active" : ""}`}
            onClick={() => setAutoRefresh((prev) => !prev)}
          >
            Auto-Refresh: {autoRefresh ? "ON" : "OFF"}
          </button>

          <select
            className="select"
            value={refreshMs}
            onChange={(e) => setRefreshMs(Number(e.target.value))}
            aria-label="Refresh interval"
          >
            <option value={2000}>Every 2s</option>
            <option value={3000}>Every 3s</option>
            <option value={5000}>Every 5s</option>
            <option value={10000}>Every 10s</option>
          </select>

          <button type="button" className="btn" onClick={fetchSummary}>
            Refresh Now
          </button>
        </div>
      </header>

      {error && (
        <div className="error-banner">
          Backend API Error: {error}. Ensure Flask is running on port 5000.
        </div>
      )}

      <LiveVideoPanel />

      <section className="kpi-grid">
        <div className="kpi-card total">
          <div className="kpi-label">Total Vehicles</div>
          <div className="kpi-value">{summary.total_vehicles}</div>
        </div>
        <div className="kpi-card in">
          <div className="kpi-label">Inbound (IN)</div>
          <div className="kpi-value">{inCount}</div>
        </div>
        <div className="kpi-card out">
          <div className="kpi-label">Outbound (OUT)</div>
          <div className="kpi-value">{outCount}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Cars</div>
          <div className="kpi-value">{summary.vehicle_types?.Car || 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Motorcycles</div>
          <div className="kpi-value">{summary.vehicle_types?.Motorcycle || 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Buses</div>
          <div className="kpi-value">{summary.vehicle_types?.Bus || 0}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Trucks</div>
          <div className="kpi-value">{summary.vehicle_types?.Truck || 0}</div>
        </div>
      </section>

      <section className="main-grid">
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Vehicle Class &amp; Direction Breakdown</h2>
            <span className="muted">
              Updated: {summary.generated_at ? formatTimestamp(summary.generated_at) : "-"}
            </span>
          </div>

          <div className="bar-list">
            {vehicleTypesList.map(([label, count]) => (
              <div className="bar-row" key={label}>
                <div className="bar-meta">
                  <span>{label}</span>
                  <span>
                    {count} ({Math.round((count / totalForPct) * 100)}%)
                  </span>
                </div>
                <div className="bar-track">
                  <div
                    className="bar-fill"
                    style={{ width: `${(count / totalForPct) * 100}%` }}
                  />
                </div>
              </div>
            ))}

            <div className="bar-row">
              <div className="bar-meta">
                <span>Direction: IN</span>
                <span>
                  {inCount} ({Math.round((inCount / dirTotal) * 100)}%)
                </span>
              </div>
              <div className="bar-track">
                <div
                  className="bar-fill in"
                  style={{ width: `${(inCount / dirTotal) * 100}%` }}
                />
              </div>
            </div>

            <div className="bar-row">
              <div className="bar-meta">
                <span>Direction: OUT</span>
                <span>
                  {outCount} ({Math.round((outCount / dirTotal) * 100)}%)
                </span>
              </div>
              <div className="bar-track">
                <div
                  className="bar-fill out"
                  style={{ width: `${(outCount / dirTotal) * 100}%` }}
                />
              </div>
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">Vehicle Color Breakdown</h2>
            <span className="muted">{summary.color_breakdown?.length || 0} colors</span>
          </div>

          {!summary.color_breakdown || summary.color_breakdown.length === 0 ? (
            <p className="muted">
              {loading ? "Loading color data..." : "No vehicle records recorded yet."}
            </p>
          ) : (
            <div className="bar-list">
              {summary.color_breakdown.map(({ color, count }) => (
                <div className="bar-row" key={color}>
                  <div className="bar-meta">
                    <span className="color-label">
                      <span
                        className="swatch"
                        style={{ backgroundColor: COLOR_HEX[color] || "#64748b" }}
                      />
                      {color}
                    </span>
                    <span>
                      {count} ({Math.round((count / totalForPct) * 100)}%)
                    </span>
                  </div>
                  <div className="bar-track">
                    <div
                      className="bar-fill"
                      style={{
                        width: `${(count / totalForPct) * 100}%`,
                        background: COLOR_HEX[color] || "#38bdf8",
                      }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Recent Vehicle Records</h2>
          <div className="controls">
            <select
              className="select"
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
              aria-label="Filter by vehicle type"
            >
              <option value="ALL">All Types</option>
              <option value="Car">Car</option>
              <option value="Motorcycle">Motorcycle</option>
              <option value="Bus">Bus</option>
              <option value="Truck">Truck</option>
            </select>
            <select
              className="select"
              value={dirFilter}
              onChange={(e) => setDirFilter(e.target.value)}
              aria-label="Filter by direction"
            >
              <option value="ALL">All Directions</option>
              <option value="IN">IN</option>
              <option value="OUT">OUT</option>
            </select>
          </div>
        </div>

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>DB ID</th>
                <th>Track ID</th>
                <th>Vehicle Type</th>
                <th>Estimated Color</th>
                <th>Direction</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {filteredRecent.length === 0 ? (
                <tr>
                  <td colSpan={6} className="muted">
                    {loading
                      ? "Loading records..."
                      : "No matching vehicle records found."}
                  </td>
                </tr>
              ) : (
                filteredRecent.map((row) => (
                  <tr key={row.id}>
                    <td>#{row.id}</td>
                    <td>{row.vehicle_id}</td>
                    <td>{row.vehicle_type}</td>
                    <td>
                      <span className="color-label">
                        <span
                          className="swatch"
                          style={{
                            backgroundColor: COLOR_HEX[row.vehicle_color] || "#64748b",
                          }}
                        />
                        {row.vehicle_color}
                      </span>
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          String(row.direction).toUpperCase() === "IN" ? "in" : "out"
                        }`}
                      >
                        {row.direction}
                      </span>
                    </td>
                    <td>{formatTimestamp(row.timestamp)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
