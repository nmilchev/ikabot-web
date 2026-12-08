/**
 * Game Dashboard — Charts, history, and real-time projection.
 * Mixed into the gameDashboard() Alpine component via Object.assign.
 */
function gameDashboardCharts() {
  return {
    historyBucketKey(date) {
      const pad = (value) => String(value).padStart(2, '0');
      return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}`;
    },

    formatHistoryLabel(date) {
      // N-101: hours for a day, day and hour for a week, days for a month
      if (this.historyPeriod === 'all') {
        return date.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit' });
      }
      if (['30d', '60d', '90d'].includes(this.historyPeriod)) {
        return date.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' });
      }
      if (this.historyPeriod === '7d') {
        return date.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit' }) + 'h';
      }
      return date.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
    },

    historyScopeLabel(visibleCards) {
      if (!visibleCards.length) return 'Sem dados';
      if (this.filterCity) return `Cidade: ${this.filterCity}`;
      if (visibleCards.length === 1) return visibleCards[0].player;
      if (this.filterAccount) return 'Conta filtrada';
      if (this.filterServer) return 'Jogador filtrado';
      return 'Geral';
    },

    historyState(metric) {
      const visibleCards = this.kpiCards();
      if (!visibleCards.length) {
        return {
          available: false,
          reason: 'Nenhuma conta visível no filtro atual.',
          scopeLabel: 'Sem dados',
        };
      }

      if (!this.historyLoaded) {
        return {
          available: false,
          reason: 'Carregando histórico...',
          scopeLabel: this.historyScopeLabel(visibleCards),
        };
      }

      // N-101: the server gives every account a value at the same instants (an account
      // counts with the last snapshot it had up to then), so each point is a full sum.
      const grouped = new Map();
      visibleCards.forEach((card) => {
        const points = this.historyMap[String(card.gameAccountId)] || [];
        const perCardBuckets = new Map();
        points.forEach((point) => {
          const parsed = new Date(point.captured_at);
          if (Number.isNaN(parsed.getTime())) return;
          const bucketKey = String(point.captured_at);
          const existing = perCardBuckets.get(bucketKey);
          const candidate = {
            ts: parsed.getTime(),
            label: this.formatHistoryLabel(parsed),
            value: Number(point[metric] || 0),
          };
          if (!existing || candidate.ts > existing.ts) {
            perCardBuckets.set(bucketKey, candidate);
          }
        });

        perCardBuckets.forEach((point, bucketKey) => {
          const existing = grouped.get(bucketKey) || {
            ts: point.ts,
            label: point.label,
            value: 0,
          };
          existing.ts = Math.max(existing.ts, point.ts);
          existing.label = point.label;
          existing.value += point.value;
          grouped.set(bucketKey, existing);
        });
      });

      const points = Array.from(grouped.values())
        .sort((a, b) => a.ts - b.ts);

      if (!points.length) {
        return {
          available: false,
          reason: 'Não há histórico salvo para o filtro atual.',
          scopeLabel: this.historyScopeLabel(visibleCards),
        };
      }

      const values = points.map((point) => Math.round(point.value));
      return {
        available: true,
        scopeLabel: this.historyScopeLabel(visibleCards),
        first: values[0],
        last: values[values.length - 1],
        delta: values[values.length - 1] - values[0],
        labels: points.map((point) => point.label),
        times: points.map((point) => point.ts),
        values,
      };
    },

    // N-307: the instants ahead of now, as many and as far apart as the history's (at most 90 days ahead)
    projectionFrame(state) {
      const times = state.times || [];
      if (times.length < 2) return null;
      const step = (times[times.length - 1] - times[0]) / (times.length - 1);
      if (!(step > 0)) return null;
      const count = Math.min(times.length - 1, Math.floor((90 * 24 * 3600000) / step));
      const now = times[times.length - 1];
      const hours = [];
      const labels = [];
      for (let index = 1; index <= count; index += 1) {
        hours.push((step * index) / 3600000);
        labels.push(this.formatHistoryLabel(new Date(now + step * index)));
      }
      return { hours, labels, nowIndex: times.length - 1, span: (step * count) / 3600000 };
    },

    projectionHorizonLabel() {
      const option = (this.historyPeriods || []).find((item) => item[0] === this.historyPeriod);
      if (option && this.historyPeriod !== 'all') return option[1];
      const frame = this.projectionFrame(this.historyState('gold'));
      return frame ? this.fmtHours(frame.span) : '';
    },

    // the dashed line ahead of now, and a mark on "agora"
    projectionStyle(nowIndex, color, softFill) {
      return {
        segment: {
          borderDash: (context) => (context.p0DataIndex >= nowIndex ? [6, 5] : undefined),
          backgroundColor: (context) => (context.p0DataIndex >= nowIndex ? softFill : undefined),
        },
      };
    },

    nowMarker(nowIndex) {
      return {
        id: 'nowMarker',
        afterDatasetsDraw: (chart) => {
          if (nowIndex === null || nowIndex === undefined) return;
          const x = chart.scales.x.getPixelForValue(nowIndex);
          const { top, bottom } = chart.chartArea;
          const g = chart.ctx;
          g.save();
          g.strokeStyle = 'rgba(80,62,30,0.35)';
          g.setLineDash([2, 3]);
          g.beginPath();
          g.moveTo(x, top);
          g.lineTo(x, bottom);
          g.stroke();
          g.setLineDash([]);
          g.fillStyle = '#7a6a4a';
          g.font = '600 10px sans-serif';
          g.fillText('agora', x + 4, top + 10);
          g.restore();
        },
      };
    },

    // N-307: each line paints only the band down to the line right under it (or the base), so colours
    // never pile on each other; where two lines cross, each band takes the colour of the line on top.
    // `soft(index)` is true for the projected part, painted lighter.
    bandFill(colors, soft) {
      return {
        id: 'bandFill',
        beforeDatasetsDraw: (chart) => {
          const metas = chart.data.datasets.map((_, index) => chart.getDatasetMeta(index)).filter((meta) => meta.visible !== false);
          if (!metas.length) return;
          const area = chart.chartArea;
          const base = Math.min(chart.scales.y.getPixelForValue(0), area.bottom);
          const count = Math.min(...metas.map((meta) => meta.data.length));
          const g = chart.ctx;
          g.save();
          g.beginPath();
          g.rect(area.left, area.top, area.right - area.left, area.bottom - area.top);
          g.clip();
          for (let i = 0; i + 1 < count; i += 1) {
            const x0 = metas[0].data[i].x;
            const x1 = metas[0].data[i + 1].x;
            const a = metas.map((meta) => meta.data[i].y);
            const b = metas.map((meta) => meta.data[i + 1].y);
            const at = (k, t) => a[k] + (b[k] - a[k]) * t;
            const cuts = [0, 1];
            for (let m = 0; m < metas.length; m += 1) {
              for (let n = m + 1; n < metas.length; n += 1) {
                const d0 = a[m] - a[n];
                const d1 = b[m] - b[n];
                if (d0 * d1 < 0) cuts.push(d0 / (d0 - d1));
              }
            }
            cuts.sort((p, q) => p - q);
            for (let c = 0; c + 1 < cuts.length; c += 1) {
              const t0 = cuts[c];
              const t1 = cuts[c + 1];
              if (t1 - t0 < 1e-6) continue;
              const mid = (t0 + t1) / 2;
              metas.forEach((meta, k) => {
                // the closest line under this one in the middle of the piece, or the base
                let under = null;
                metas.forEach((_, j) => {
                  if (j === k) return;
                  const gap = at(j, mid) - at(k, mid);
                  if (gap > 0 && (under === null || at(j, mid) < at(under, mid))) under = j;
                });
                const floor = (t) => (under === null ? base : at(under, t));
                const xa = x0 + (x1 - x0) * t0;
                const xb = x0 + (x1 - x0) * t1;
                g.fillStyle = colors[meta.index] + (soft(i) ? '17' : '33');
                g.beginPath();
                g.moveTo(xa, at(k, t0));
                g.lineTo(xb, at(k, t1));
                g.lineTo(xb, floor(t1));
                g.lineTo(xa, floor(t0));
                g.closePath();
                g.fill();
              });
            }
          }
          g.restore();
        },
      };
    },

    destroyChart(name) {
      if (this._charts[name]) {
        this._charts[name].destroy();
        delete this._charts[name];
      }
    },

    renderHistoryChart(metric, canvasId, palette) {
      const canvas = document.getElementById(canvasId);
      const chartName = `${metric}-${canvasId}`;
      this.destroyChart(chartName);

      if (!canvas || !window.Chart) return;
      const state = this.historyState(metric);
      if (!state.available || !state.values.length) return;

      const ctx = canvas.getContext('2d');
      const gradient = ctx.createLinearGradient(0, 0, 0, canvas.height || 220);
      gradient.addColorStop(0, palette.fillTop);
      gradient.addColorStop(1, palette.fillBottom);

      // N-307: gold goes on ahead of now at the current pace of each account
      const frame = metric === 'gold' ? this.projectionFrame(state) : null;
      let labels = state.labels;
      let values = state.values;
      if (frame) {
        const start = this.projectGold(0);
        labels = state.labels.concat(frame.labels);
        values = state.values.concat(frame.hours.map((hours) => Math.round(state.last + this.projectGold(hours) - start)));
      }

      this._charts[chartName] = new window.Chart(ctx, {
        type: 'line',
        plugins: frame ? [this.nowMarker(frame.nowIndex)] : [],
        data: {
          labels,
          datasets: [{
            ...(frame ? this.projectionStyle(frame.nowIndex, palette.line, palette.fillBottom) : {}),
            data: values,
            borderColor: palette.line,
            backgroundColor: gradient,
            borderWidth: 3,
            pointRadius: 0,
            pointHoverRadius: 5,
            pointHitRadius: 12,
            // N-101: a smooth line that never goes above or below its own points
            cubicInterpolationMode: 'monotone',
            tension: 0,
            fill: true,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { display: false },
            tooltip: {
              displayColors: false,
              callbacks: {
                label: (context) => (metric === 'income' ? this.signedFmt(context.parsed.y) : this.fmt(context.parsed.y)),
                afterLabel: (context) => {
                  const change = context.parsed.y - state.values[0];
                  return change ? `${this.signedFmt(Math.round(change))} desde o início` : '';
                },
              },
            },
          },
          scales: {
            x: {
              grid: { display: false },
              ticks: {
                color: palette.axis,
                maxRotation: 0,
                autoSkip: true,
                maxTicksLimit: 6,
              },
            },
            y: {
              beginAtZero: false,
              // N-101: a change of a fraction of a percent must not look like a cliff
              ...this.historyAxisRange(values),
              grid: { color: palette.grid },
              ticks: {
                color: palette.axis,
                maxTicksLimit: 6,
                callback: (value) => (metric === 'income' && value > 0 ? '+' : '') + this.compactFmt(value),
              },
            },
          },
        },
      });
    },

    // Room around the series: at least 4% of its size, so tiny changes stay tiny
    historyAxisRange(values) {
      if (!values || !values.length) return {};
      const low = Math.min(...values);
      const high = Math.max(...values);
      const size = Math.max(Math.abs(high), Math.abs(low), 1);
      const pad = Math.max((high - low) * 0.35, size * 0.02);
      const min = low - pad;
      return { suggestedMin: low >= 0 ? Math.max(min, 0) : min, suggestedMax: high + pad };
    },

    // N-101: resources over time, one band per resource in its own colour
    resourceHistorySeries() {
      const total = this.historyState('resources');
      if (!total.available) return null;
      const series = this.resourceTheme.map((resource) => ({ ...resource, state: this.historyState(resource.key) }));
      if (series.some((item) => !item.state.available)) return null;
      return { labels: total.labels, series };
    },

    // N-307: the resource cards pick what the history chart shows — one, several, or none for all
    pickResourceChart(key) {
      const keys = this.resourceChartKeys;
      this.resourceChartKeys = keys.includes(key) ? keys.filter((item) => item !== key) : keys.concat(key);
      this.$nextTick(() => this.renderResourceHistoryChart('resources-history-chart'));
    },

    resourceChartPicked(key) {
      return this.resourceChartKeys.includes(key);
    },

    // {first, delta, last} of what the chart shows: the total, or the sum of the picked resources
    resourceChartFooter() {
      const keys = this.resourceChartKeys.length ? this.resourceChartKeys : null;
      if (!keys) return this.historyState('resources');
      const states = keys.map((key) => this.historyState(key)).filter((state) => state.available);
      const sum = (field) => states.reduce((total, state) => total + (state[field] || 0), 0);
      return { first: sum('first'), delta: sum('delta'), last: sum('last') };
    },

    renderResourceHistoryChart(canvasId) {
      const canvas = document.getElementById(canvasId);
      const chartName = `resources-${canvasId}`;
      this.destroyChart(chartName);
      if (!canvas || !window.Chart) return;
      const data = this.resourceHistorySeries();
      if (!data) return;
      // N-307: each resource goes on ahead of now, city by city, stopping where its warehouse is full
      const frame = this.projectionFrame(this.historyState('resources'));
      const labels = frame ? data.labels.concat(frame.labels) : data.labels;
      const ahead = (item) => {
        if (!frame) return item.state.values;
        const start = this.projectResource(item.key, 0);
        return item.state.values.concat(frame.hours.map((hours) => Math.round(item.state.last + this.projectResource(item.key, hours) - start)));
      };
      // N-307: lines side by side, each at its own amount (stacked areas made the top one read as the sum)
      const lines = Object.fromEntries(data.series.map((item) => [item.key, ahead(item)]));
      const picked = this.resourceChartKeys;
      const shown = data.series.filter((item) => !picked.length || picked.includes(item.key));
      const datasets = shown.map((item) => ({
        ...(frame ? this.projectionStyle(frame.nowIndex, item.color, 'transparent') : {}),
        label: item.label,
        data: lines[item.key],
        borderColor: item.color,
        backgroundColor: item.color,
        borderWidth: 2,
        pointRadius: 0,
        pointHoverRadius: 4,
        pointHitRadius: 12,
        tension: 0,
        fill: false,
      }));
      const bands = this.bandFill(shown.map((item) => item.color), (index) => Boolean(frame) && index >= frame.nowIndex);
      const totals = labels.map((_, index) => data.series.reduce((sum, item) => sum + (lines[item.key][index] || 0), 0));
      const values = datasets.flatMap((dataset) => dataset.data);
      this._charts[chartName] = new window.Chart(canvas.getContext('2d'), {
        type: 'line',
        plugins: frame ? [bands, this.nowMarker(frame.nowIndex)] : [bands],
        data: { labels, datasets },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { display: false },
            tooltip: {
              callbacks: {
                label: (context) => ` ${context.dataset.label}: ${this.fmt(context.parsed.y)}`,
                footer: (items) => (items.length ? `Total: ${this.fmt(totals[items[0].dataIndex])}` : ''),
              },
            },
          },
          scales: {
            x: { grid: { display: false }, ticks: { color: '#8a7a60', maxRotation: 0, autoSkip: true, maxTicksLimit: 7 } },
            y: {
              ...(picked.length ? this.historyAxisRange(values) : { beginAtZero: true }),
              grid: { color: 'rgba(140,99,53,0.10)' },
              ticks: { color: '#8a7a60', maxTicksLimit: 6, callback: (value) => this.compactFmt(value) },
            },
          },
        },
      });
    },

    renderResourceCompositionChart(canvasId) {
      const canvas = document.getElementById(canvasId);
      const chartName = `composition-${canvasId}`;
      this.destroyChart(chartName);
      if (!canvas || !window.Chart) return;
      const parts = this.resourceTypeBreakdown();
      if (!parts.some((part) => part.value > 0)) return;
      this._charts[chartName] = new window.Chart(canvas.getContext('2d'), {
        type: 'doughnut',
        data: { labels: parts.map((part) => part.label), datasets: [{ data: parts.map((part) => part.value), backgroundColor: parts.map((part) => part.color), borderColor: '#fffdf8', borderWidth: 2 }] },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          animation: false,
          cutout: '62%',
          plugins: {
            legend: { display: false },
            tooltip: { callbacks: { label: (context) => ` ${context.label}: ${this.fmt(context.parsed)} (${parts[context.dataIndex].share}%)` } },
          },
        },
      });
    },

    renderKpiCharts() {
      if (!window.Chart) return;

      const chartConfigs = {
        gold: { metric: 'gold', canvasId: 'gold-history-chart', palette: { line: '#a67c00', fillTop: 'rgba(166, 124, 0, 0.30)', fillBottom: 'rgba(166, 124, 0, 0.02)', axis: '#8b6914', grid: 'rgba(139, 105, 20, 0.14)' } },
        income: { metric: 'income', canvasId: 'income-history-chart', palette: { line: '#2d7a2d', fillTop: 'rgba(45, 122, 45, 0.28)', fillBottom: 'rgba(45, 122, 45, 0.03)', axis: '#5c7a3a', grid: 'rgba(45, 122, 45, 0.10)' } },
        resources: { metric: 'resources', canvasId: 'resources-history-chart', palette: { line: '#8c6335', fillTop: 'rgba(140, 99, 53, 0.24)', fillBottom: 'rgba(140, 99, 53, 0.03)', axis: '#7a5a2d', grid: 'rgba(122, 90, 45, 0.10)' } },
        cities: { metric: 'cities', canvasId: 'cities-history-chart', palette: { line: '#4f86b9', fillTop: 'rgba(79, 134, 185, 0.24)', fillBottom: 'rgba(79, 134, 185, 0.03)', axis: '#4a6d89', grid: 'rgba(79, 134, 185, 0.10)' } },
        troops: { metric: 'troops', canvasId: 'troops-history-chart', palette: { line: '#bb5143', fillTop: 'rgba(187, 81, 67, 0.24)', fillBottom: 'rgba(187, 81, 67, 0.03)', axis: '#8c4c45', grid: 'rgba(187, 81, 67, 0.10)' } },
        ships: { metric: 'ships', canvasId: 'ships-history-chart', palette: { line: '#4a7c9e', fillTop: 'rgba(74, 124, 158, 0.24)', fillBottom: 'rgba(74, 124, 158, 0.03)', axis: '#4a6d89', grid: 'rgba(74, 124, 158, 0.10)' } },
        score: { metric: 'score', canvasId: 'score-history-chart', palette: { line: '#8e6fb0', fillTop: 'rgba(142, 111, 176, 0.26)', fillBottom: 'rgba(142, 111, 176, 0.03)', axis: '#6f5a8c', grid: 'rgba(142, 111, 176, 0.10)' } },
      };

      for (const [key, config] of Object.entries(chartConfigs)) {
        if (this.kpiModal === key) {
          this.$nextTick(() => {
            window.setTimeout(() => {
              if (key === 'resources') {
                this.renderResourceHistoryChart(config.canvasId);
                this.renderResourceCompositionChart('resources-composition-chart');
              } else {
                this.renderHistoryChart(config.metric, config.canvasId, config.palette);
              }
            }, 30);
          });
        } else {
          this.destroyChart(`${config.metric}-${config.canvasId}`);
          if (key === 'resources') {
            this.destroyChart(`resources-${config.canvasId}`);
            this.destroyChart('composition-resources-composition-chart');
          }
        }
      }
    },

    // ── Real-time Resource Projection ──

    initProjectionValues() {
      const numberFormatter = this._numberFormatter;
      const nowSec = () => Date.now() / 1000;

      const updateNode = (node) => {
        const base = parseFloat(node.dataset.base || '0');
        const rate = parseFloat(node.dataset.rate || '0');
        const capacity = parseFloat(node.dataset.capacity || '0');
        const epoch = parseInt(node.dataset.snapshotEpoch || '0', 10);

        let value = base;
        if (epoch > 0 && rate !== 0) {
          const elapsed = Math.max(0, (nowSec() - epoch) / 3600);
          value = base + (rate * elapsed);
        }
        if (capacity > 0) value = Math.min(value, capacity);
        value = Math.max(0, value);

        const txt = numberFormatter.format(Math.floor(value));
        if (node.textContent !== txt) node.textContent = txt;
      };

      const parseNum = (s) => parseInt((s || '').replace(/\D/g, '') || '0', 10);

      const updateTotals = () => {
        document.querySelectorAll('.js-projected-total').forEach((node) => {
          const tr = node.closest('tr');
          if (!tr) return;
          let sum = 0;
          tr.querySelectorAll('.js-projected-resource').forEach((r) => { sum += parseNum(r.textContent); });
          const txt = numberFormatter.format(sum);
          if (node.textContent !== txt) node.textContent = txt;
        });

        document.querySelectorAll('.js-projected-col-total').forEach((node) => {
          const col = parseInt(node.dataset.col, 10);
          const table = node.closest('table');
          if (!table) return;
          let sum = 0;
          table.querySelectorAll('tbody tr .js-projected-resource').forEach((r) => {
            const tr = r.closest('tr');
            if (!tr || tr.dataset.cityOut === '1' || tr.querySelector('.js-projected-col-total')) return;
            const resources = tr.querySelectorAll('.js-projected-resource');
            if (resources[col] === r) sum += parseNum(r.textContent);
          });
          const txt = numberFormatter.format(sum);
          if (node.textContent !== txt) node.textContent = txt;
        });

        document.querySelectorAll('.js-projected-grand-total').forEach((node) => {
          const table = node.closest('table');
          if (!table) return;
          let sum = 0;
          table.querySelectorAll('.js-projected-total').forEach((t) => {
            const row = t.closest('tr');
            if (row && row.dataset.cityOut === '1') return;
            sum += parseNum(t.textContent);
          });
          const txt = numberFormatter.format(sum);
          if (node.textContent !== txt) node.textContent = txt;
        });
      };

      const tick = (ts) => {
        if (ts - this._lastProjectionUpdate >= 1000) {
          document.querySelectorAll('.js-projected-resource').forEach(updateNode);
          updateTotals();
          this._lastProjectionUpdate = ts;
        }
        this._projectionRAF = requestAnimationFrame(tick);
      };

      if (this._projectionRAF) cancelAnimationFrame(this._projectionRAF);
      document.querySelectorAll('.js-projected-resource').forEach(updateNode);
      updateTotals();
      this._projectionRAF = requestAnimationFrame(tick);
    },
  };
}
