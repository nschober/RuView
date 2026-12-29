/**
 * SensingTab — Live WiFi Sensing Visualization
 *
 * Connects to the sensing WebSocket service and renders:
 *   1. A 3D Gaussian-splat signal field (via gaussian-splats.js)
 *   2. An overlay HUD with real-time metrics (RSSI, variance, bands, classification)
 */

import { sensingService } from '../services/sensing.service.js';
import { GaussianSplatRenderer } from './gaussian-splats.js';

export class SensingTab {
  /** @param {HTMLElement} container - the #sensing section element */
  constructor(container) {
    this.container = container;
    this.splatRenderer = null;
    this._unsubData = null;
    this._unsubState = null;
    this._resizeObserver = null;
    this._threeLoaded = false;
    this._classicTimer = null;
    this.initialized = false;
  }

  async init() {
    if (this.initialized) return;
    this.initialized = true;
    this._buildDOM();
    this._connectService();
    this._startClassicAdapterPolling();
    this.container.classList.add('classic-adapter-active');
    this._buildClassicLabelBoard();
    this._loadThree().then(() => {
      this._initSplatRenderer();
      this._setupResize();
    }).catch((error) => {
      console.warn('[SensingTab] 3D renderer unavailable; measured adapters remain active:', error.message);
      const viewport = this.container.querySelector('#sensingViewport');
      if (viewport) viewport.innerHTML = '<div class="sensing-loading">3D renderer unavailable — classic RF adapter remains live above.</div>';
    });
    document.body.classList.add('ruview-classic-sensing-active');
  }

  // ---- DOM construction --------------------------------------------------

  _buildDOM() {
    this.container.innerHTML = `
      <h2>Live WiFi Sensing</h2>

      <!-- Data-source status banner — updated by _onStateChange -->
      <div id="sensingSourceBanner" class="sensing-source-banner sensing-source-reconnecting"
           role="status" aria-live="polite">
        RECONNECTING...
      </div>

      <section class="sensing-card classic-csi-card" aria-labelledby="classicCsiTitle">
        <div class="classic-csi-heading">
          <div>
            <div class="sensing-card-title" id="classicCsiTitle">Classic ESP32 CSI Adapter</div>
            <div class="classic-csi-subtitle">Amplitude-only research input · separate from RuView pose inference</div>
          </div>
          <span class="classic-csi-health" id="classicCsiHealth">CHECKING LINK</span>
        </div>
        <div class="classic-csi-grid">
          <div class="classic-csi-plot-wrap">
            <canvas id="classicCsiPlot" width="720" height="180" aria-label="Recent measured CSI link-change trace; this is not a room-position plot"></canvas>
            <div class="classic-csi-caption">Measured temporal link change · not room position</div>
          </div>
          <div class="classic-csi-readouts">
            <div><span>LINK</span><strong id="classicCsiLink">Waiting for receiver</strong></div>
            <div><span>CSI RATE</span><strong id="classicCsiRate">—</strong></div>
            <div><span>RSSI / CHANNEL</span><strong id="classicCsiRadio">—</strong></div>
            <div><span>LINK CHANGE</span><strong id="classicCsiScore">—</strong></div>
            <div><span>CAPTURED FRAMES</span><strong id="classicCsiFrames">0</strong></div>
            <button class="btn btn--secondary" id="classicCsiCalibrate" type="button">Calibrate empty interval</button>
            <span id="classicCsiCalibration" class="classic-csi-calibration">Baseline not calibrated</span>
          </div>
        </div>
        <p class="classic-csi-limit" id="classicCsiLimit">One transmitter-to-receiver path can indicate a changing RF link. It cannot identify a blip location or floor by itself. Missing CSI is shown as unavailable, not as no movement.</p>
        <details class="classic-csi-labels">
          <summary>Manual movement labels · training records only</summary>
          <div class="classic-csi-label-grid" id="classicCsiLabelGrid"></div>
          <div class="classic-csi-label-note" id="classicCsiLabelNote">Labels require an intentionally empty calibration and 20 fresh CSI frames. A click records operator ground truth; it is not an AI prediction.</div>
        </details>
      </section>

      <div class="sensing-layout">
        <!-- 3D viewport -->
        <div class="sensing-viewport" id="sensingViewport">
          <div class="sensing-loading">Loading 3D engine...</div>
        </div>

        <!-- Side panel -->
        <div class="sensing-panel">
          <!-- Connection -->
          <div class="sensing-card">
            <div class="sensing-card-title">Connection</div>
            <div class="sensing-connection">
              <span class="sensing-dot" id="sensingDot"></span>
              <span id="sensingState">Connecting...</span>
              <span class="sensing-source" id="sensingSource"></span>
            </div>
          </div>

          <!-- RSSI -->
          <div class="sensing-card">
            <div class="sensing-card-title">RSSI</div>
            <div class="sensing-big-value" id="sensingRssi">-- dBm</div>
            <canvas id="sensingSparkline" width="200" height="40"></canvas>
          </div>

          <!-- Signal Features -->
          <div class="sensing-card">
            <div class="sensing-card-title">Signal Features</div>
            <div class="sensing-meters">
              <div class="sensing-meter">
                <label>Variance</label>
                <div class="sensing-bar"><div class="sensing-bar-fill" id="barVariance"></div></div>
                <span class="sensing-meter-val" id="valVariance">0</span>
              </div>
              <div class="sensing-meter">
                <label>Motion Band</label>
                <div class="sensing-bar"><div class="sensing-bar-fill motion" id="barMotion"></div></div>
                <span class="sensing-meter-val" id="valMotion">0</span>
              </div>
              <div class="sensing-meter">
                <label>Breathing Band</label>
                <div class="sensing-bar"><div class="sensing-bar-fill breath" id="barBreath"></div></div>
                <span class="sensing-meter-val" id="valBreath">0</span>
              </div>
              <div class="sensing-meter">
                <label>Spectral Power</label>
                <div class="sensing-bar"><div class="sensing-bar-fill spectral" id="barSpectral"></div></div>
                <span class="sensing-meter-val" id="valSpectral">0</span>
              </div>
            </div>
          </div>

          <!-- Classification -->
          <div class="sensing-card">
            <div class="sensing-card-title">Classification</div>
            <div class="sensing-classification" id="sensingClassification">
              <div class="sensing-class-label" id="classLabel">ABSENT</div>
              <div class="sensing-confidence">
                <label>Confidence</label>
                <div class="sensing-bar"><div class="sensing-bar-fill confidence" id="barConfidence"></div></div>
                <span class="sensing-meter-val" id="valConfidence">0%</span>
              </div>
            </div>
          </div>

          <!-- Setup info -->
          <div class="sensing-card">
            <div class="sensing-card-title">About This Data</div>
            <p class="sensing-about-text">
              Metrics are computed from WiFi Channel State Information (CSI).
              With <strong><span id="sensingNodeCount">0</span> ESP32 node(s)</strong> you get presence detection, breathing
              estimation, and gross motion. Add <strong>3-4+ ESP32 nodes</strong>
              around the room for spatial resolution and limb-level tracking.
            </p>
          </div>

          <!-- Node Status -->
          <div class="sensing-card" id="sensingNodeCards">
            <div class="sensing-card-title">NODE STATUS</div>
            <div id="nodeStatusContainer"></div>
          </div>

          <!-- Extra info -->
          <div class="sensing-card">
            <div class="sensing-card-title">Details</div>
            <div class="sensing-details">
              <div class="sensing-detail-row">
                <span>Dominant Freq</span><span id="valDomFreq">0 Hz</span>
              </div>
              <div class="sensing-detail-row">
                <span>Change Points</span><span id="valChangePoints">0</span>
              </div>
              <div class="sensing-detail-row">
                <span>Sample Rate</span><span id="valSampleRate">--</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  _startClassicAdapterPolling() {
    const update = async () => {
      try {
        const response = await fetch('/api/state', { cache: 'no-store' });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        this._renderClassicAdapter(await response.json());
      } catch (_) {
        this._renderClassicAdapter(null);
      }
    };
    update();
    this._classicTimer = setInterval(update, 1000);
    const button = this.container.querySelector('#classicCsiCalibrate');
    button?.addEventListener('click', async () => {
      button.disabled = true;
      try {
        const response = await fetch('/api/calibrate', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'start' })
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.detail || 'Calibration request rejected');
        this._renderClassicAdapter(data);
      } catch (error) {
        const label = this.container.querySelector('#classicCsiCalibration');
        if (label) label.textContent = `Calibration unavailable: ${error.message}`;
      } finally {
        button.disabled = false;
      }
    });
  }

  _buildClassicLabelBoard() {
    const grid = this.container.querySelector('#classicCsiLabelGrid');
    if (!grid) return;
    const layers = [
      ['above_device', 'ABOVE DEVICE'],
      ['device_level', 'DEVICE LEVEL'],
      ['below_device', 'BELOW DEVICE'],
    ];
    const directions = [['NW', '↖ NW'], ['N', '↑ N'], ['NE', '↗ NE'], ['W', '← W'],
      ['E', '→ E'], ['SW', '↙ SW'], ['S', '↓ S'], ['SE', '↘ SE']];
    for (const [layer, title] of layers) {
      const column = document.createElement('section');
      column.className = 'classic-csi-label-column';
      const heading = document.createElement('h4'); heading.textContent = title;
      const buttons = document.createElement('div'); buttons.className = 'classic-csi-label-buttons';
      for (const [direction, label] of directions) {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'btn btn--secondary'; button.textContent = label;
        button.addEventListener('click', async () => {
          button.disabled = true;
          try {
            const response = await fetch('/api/annotate', {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ layer, direction })
            });
            const result = await response.json();
            button.classList.remove('classic-label-accepted', 'classic-label-rejected');
            button.classList.add(response.ok && result.accepted ? 'classic-label-accepted' : 'classic-label-rejected');
            const note = this.container.querySelector('#classicCsiLabelNote');
            if (note) note.textContent = result.detail || 'Manual label recorded';
            setTimeout(() => button.classList.remove('classic-label-accepted', 'classic-label-rejected'), 3000);
          } catch (error) {
            button.classList.add('classic-label-rejected');
            const note = this.container.querySelector('#classicCsiLabelNote');
            if (note) note.textContent = `Label service unavailable: ${error.message}`;
            setTimeout(() => button.classList.remove('classic-label-rejected'), 3000);
          } finally {
            button.disabled = false;
          }
        });
        buttons.appendChild(button);
      }
      column.append(heading, buttons);
      grid.appendChild(column);
    }
  }

  _renderClassicAdapter(data) {
    window.dispatchEvent(new CustomEvent('ruview-classic-adapter-state', {
      detail: { quality: data?.quality || 'unavailable' }
    }));
    const health = this.container.querySelector('#classicCsiHealth');
    const setText = (id, value) => {
      const el = this.container.querySelector('#' + id);
      if (el) el.textContent = value;
    };
    if (!data || data.quality === 'unavailable') {
      if (health) { health.textContent = 'SIGNAL UNAVAILABLE'; health.dataset.quality = 'unavailable'; }
      setText('classicCsiLink', data?.quality_reason || 'Classic ESP32 adapter is not connected');
      setText('classicCsiRate', '—');
      setText('classicCsiRadio', '—');
      setText('classicCsiScore', '—');
      setText('classicCsiFrames', String(data?.frames_total || 0));
      setText('classicCsiCalibration', 'No current CSI baseline');
      this._drawClassicTrace([]);
      return;
    }
    if (health) {
      health.textContent = data.quality === 'good' ? 'CSI LIVE' : 'CSI DEGRADED';
      health.dataset.quality = data.quality;
    }
    setText('classicCsiLink', `${data.mode === 'pi-ap' ? 'Pi AP' : 'ESP-NOW'} · receiver${data.receiver_ip ? ' · ' + data.receiver_ip : ''}`);
    setText('classicCsiRate', `${Number(data.rate_hz || 0).toFixed(1)} Hz`);
    setText('classicCsiRadio', `${data.rssi_dbm ?? '—'} dBm · CH ${data.channel ?? '—'}`);
    setText('classicCsiScore', data.motion_score == null ? '—' : `${Math.round(data.motion_score)} / 100`);
    setText('classicCsiFrames', String(data.frames_total || 0));
    setText('classicCsiCalibration', data.calibration === 'ready'
      ? `Baseline ready · ${data.calibration_frames}/${data.calibration_required}`
      : data.calibration === 'collecting'
        ? `Collecting quiet baseline · ${data.calibration_frames}/${data.calibration_required}`
        : 'Baseline not calibrated');
    this._drawClassicTrace(data.history || []);
  }

  _drawClassicTrace(points) {
    const canvas = this.container.querySelector('#classicCsiPlot');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const { width, height } = canvas;
    ctx.clearRect(0, 0, width, height);
    ctx.fillStyle = '#0a0a12'; ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = 'rgba(255,255,255,.12)'; ctx.lineWidth = 1;
    for (let i = 1; i < 4; i++) {
      const y = height * i / 4; ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke();
    }
    if (points.length < 2) return;
    const values = points.map(point => Number(point.adjacent_change) || 0);
    const max = Math.max(1, ...values);
    ctx.beginPath(); ctx.strokeStyle = '#32b8c6'; ctx.lineWidth = 2;
    values.forEach((value, index) => {
      const x = index * width / (values.length - 1);
      const y = height - 8 - value / max * (height - 16);
      index ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.stroke();
  }

  // ---- Three.js loading --------------------------------------------------

  async _loadThree() {
    if (window.THREE) {
      this._threeLoaded = true;
      return;
    }

    return new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = 'https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js';
      script.onload = () => {
        this._threeLoaded = true;
        resolve();
      };
      script.onerror = () => reject(new Error('Failed to load Three.js'));
      document.head.appendChild(script);
    });
  }

  // ---- Splat renderer ----------------------------------------------------

  _initSplatRenderer() {
    const viewport = this.container.querySelector('#sensingViewport');
    if (!viewport) return;

    // Remove loading message
    viewport.innerHTML = '';

    try {
      this.splatRenderer = new GaussianSplatRenderer(viewport, {
        width: viewport.clientWidth,
        height: viewport.clientHeight || 500,
      });
    } catch (e) {
      console.error('[SensingTab] Failed to init splat renderer:', e);
      viewport.innerHTML = '<div class="sensing-loading">3D rendering unavailable</div>';
    }
  }

  // ---- Service connection ------------------------------------------------

  _connectService() {
    sensingService.start();

    this._unsubData = sensingService.onData((data) => this._onSensingData(data));
    this._unsubState = sensingService.onStateChange((state) => this._onStateChange(state));
  }

  _onSensingData(data) {
    // Update 3D view
    if (this.splatRenderer) {
      this.splatRenderer.update(data);
    }

    // Update HUD
    this._updateHUD(data);

    // Update per-node panels
    this._updateNodePanels(data);
  }

  _onStateChange(state) {
    const dot    = this.container.querySelector('#sensingDot');
    const text   = this.container.querySelector('#sensingState');
    const banner = this.container.querySelector('#sensingSourceBanner');

    if (dot && text) {
      const stateLabels = {
        disconnected: 'Disconnected',
        connecting:   'Connecting...',
        connected:    'Connected',
        reconnecting: 'Reconnecting...',
        simulated:    'Simulated',
        'auth-required': 'API token required',
      };
      dot.className = 'sensing-dot ' + state;
      text.textContent = stateLabels[state] || state;
    }

    if (banner) {
      // Map the service's dataSource to banner text and CSS modifier class.
      const dataSource = sensingService.dataSource;
      const bannerConfig = {
        'live':              { text: `LIVE \u2014 ${sensingService.liveSourceLabel}`, cls: 'sensing-source-live' },
        'server-simulated':  { text: 'SIMULATED \u2014 NO HARDWARE',        cls: 'sensing-source-server-sim' },
        'reconnecting':      { text: 'RECONNECTING...',                    cls: 'sensing-source-reconnecting' },
        'unreachable':       { text: 'NO DATA \u2014 SERVER UNREACHABLE',   cls: 'sensing-source-simulated' },
        'simulated':         { text: 'INVENTED DATA \u2014 NOT MEASURED',   cls: 'sensing-source-simulated' },
        'auth-required':     { text: 'API TOKEN REQUIRED \u2014 SETTINGS \u2192 API ACCESS', cls: 'sensing-source-simulated' },
      };
      const cfg = bannerConfig[dataSource] || bannerConfig.reconnecting;
      banner.textContent = cfg.text;
      banner.className = 'sensing-source-banner ' + cfg.cls;
    }
  }

  // ---- HUD update --------------------------------------------------------

  _updateHUD(data) {
    const f = data.features || {};
    const c = data.classification || {};

    // Node count
    const nodeCount = (data.nodes || []).length;
    const countEl = this.container.querySelector('#sensingNodeCount');
    if (countEl) countEl.textContent = String(nodeCount);

    // RSSI
    this._setText('sensingRssi', `${(f.mean_rssi || -80).toFixed(1)} dBm`);
    this._setText('sensingSource', data.source || '');

    // Bars (scale to 0-100%)
    this._setBar('barVariance', f.variance, 10, 'valVariance', f.variance);
    this._setBar('barMotion', f.motion_band_power, 0.5, 'valMotion', f.motion_band_power);
    this._setBar('barBreath', f.breathing_band_power, 0.3, 'valBreath', f.breathing_band_power);
    this._setBar('barSpectral', f.spectral_power, 2.0, 'valSpectral', f.spectral_power);

    // Classification
    const label = this.container.querySelector('#classLabel');
    if (label) {
      const level = (c.motion_level || 'absent').toUpperCase();
      label.textContent = level;
      label.className = 'sensing-class-label ' + (c.motion_level || 'absent');
    }

    const confPct = ((c.confidence || 0) * 100).toFixed(0);
    this._setBar('barConfidence', c.confidence, 1.0, 'valConfidence', confPct + '%');

    // Details
    this._setText('valDomFreq', (f.dominant_freq_hz || 0).toFixed(3) + ' Hz');
    this._setText('valChangePoints', String(f.change_points || 0));
    const srcLabel = (data.source === 'simulated' || data.source === 'simulate') ? 'sim' : data.source || 'live';
    this._setText('valSampleRate', srcLabel);

    // Sparkline
    this._drawSparkline();
  }

  _setText(id, text) {
    const el = this.container.querySelector('#' + id);
    if (el) el.textContent = text;
  }

  _setBar(barId, value, maxVal, valId, displayVal) {
    const bar = this.container.querySelector('#' + barId);
    if (bar) {
      const pct = Math.min(100, Math.max(0, ((value || 0) / maxVal) * 100));
      bar.style.width = pct + '%';
    }
    if (valId && displayVal != null) {
      const el = this.container.querySelector('#' + valId);
      if (el) el.textContent = typeof displayVal === 'number' ? displayVal.toFixed(3) : displayVal;
    }
  }

  _drawSparkline() {
    const canvas = this.container.querySelector('#sensingSparkline');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const history = sensingService.getRssiHistory();
    if (history.length < 2) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const min = Math.min(...history) - 2;
    const max = Math.max(...history) + 2;
    const range = max - min || 1;

    ctx.beginPath();
    ctx.strokeStyle = '#32b8c6';
    ctx.lineWidth = 1.5;

    for (let i = 0; i < history.length; i++) {
      const x = (i / (history.length - 1)) * w;
      const y = h - ((history[i] - min) / range) * h;
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }

  // ---- Per-node panels ---------------------------------------------------

  _updateNodePanels(data) {
    const container = this.container.querySelector('#nodeStatusContainer');
    if (!container) return;
    const nodeFeatures = data.node_features || [];
    if (nodeFeatures.length === 0) {
      container.textContent = '';
      const msg = document.createElement('div');
      msg.style.cssText = 'color:#888;font-size:12px;padding:8px;';
      msg.textContent = 'No nodes detected';
      container.appendChild(msg);
      return;
    }
    const NODE_COLORS = ['#00ccff', '#ff6600', '#00ff88', '#ff00cc', '#ffcc00', '#8800ff', '#00ffcc', '#ff0044'];
    container.textContent = '';
    for (const nf of nodeFeatures) {
      const color = NODE_COLORS[nf.node_id % NODE_COLORS.length];
      const statusColor = nf.stale ? '#888' : '#0f0';

      const row = document.createElement('div');
      row.style.cssText = `display:flex;align-items:center;gap:8px;padding:6px 8px;margin-bottom:4px;background:rgba(255,255,255,0.03);border-radius:6px;border-left:3px solid ${color};`;

      const idCol = document.createElement('div');
      idCol.style.minWidth = '50px';
      const nameEl = document.createElement('div');
      nameEl.style.cssText = `font-size:11px;font-weight:600;color:${color};`;
      nameEl.textContent = 'Node ' + nf.node_id;
      const statusEl = document.createElement('div');
      statusEl.style.cssText = `font-size:9px;color:${statusColor};`;
      statusEl.textContent = nf.stale ? 'STALE' : 'ACTIVE';
      idCol.appendChild(nameEl);
      idCol.appendChild(statusEl);

      const metricsCol = document.createElement('div');
      metricsCol.style.cssText = 'flex:1;font-size:10px;color:#aaa;';
      metricsCol.textContent = (nf.rssi_dbm || -80).toFixed(0) + ' dBm · var ' + (nf.features?.variance || 0).toFixed(1);

      const classCol = document.createElement('div');
      classCol.style.cssText = 'font-size:10px;font-weight:600;color:#ccc;';
      const motion = (nf.classification?.motion_level || 'absent').toUpperCase();
      const conf = ((nf.classification?.confidence || 0) * 100).toFixed(0);
      classCol.textContent = motion + ' ' + conf + '%';

      row.appendChild(idCol);
      row.appendChild(metricsCol);
      row.appendChild(classCol);
      container.appendChild(row);
    }
  }

  // ---- Resize ------------------------------------------------------------

  _setupResize() {
    const viewport = this.container.querySelector('#sensingViewport');
    if (!viewport || !window.ResizeObserver) return;

    this._resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        if (this.splatRenderer) {
          this.splatRenderer.resize(entry.contentRect.width, entry.contentRect.height);
        }
      }
    });
    this._resizeObserver.observe(viewport);
  }

  // ---- Cleanup -----------------------------------------------------------

  dispose() {
    if (this._classicTimer) clearInterval(this._classicTimer);
    if (this._unsubData) this._unsubData();
    if (this._unsubState) this._unsubState();
    if (this._resizeObserver) this._resizeObserver.disconnect();
    if (this.splatRenderer) this.splatRenderer.dispose();
    this.container.classList.remove('classic-adapter-active');
    document.body.classList.remove('ruview-classic-sensing-active');
    sensingService.stop();
    this.initialized = false;
  }
}
