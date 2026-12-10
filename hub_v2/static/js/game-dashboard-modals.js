/**
 * Game Dashboard — Modal data functions (insights, rankings, compositions).
 * Mixed into the gameDashboard() Alpine component via Object.assign.
 */
function gameDashboardModals() {
  return {
    enrichCardMetrics(card) {
      const gross = Math.max(card.grossIncome || 0, 0);
      const upkeepAbs = Math.abs(Math.min(card.upkeep || 0, 0));
      const scientistsAbs = Math.abs(Math.min(card.scientists || 0, 0));
      const expenseBase = gross + upkeepAbs + scientistsAbs;
      const delta24 = card.income * 24;
      let hoursToZero = null;
      if (card.income < 0 && card.gold > 0) {
        hoursToZero = card.gold / Math.abs(card.income);
      }
      return {
        ...card,
        delta24,
        hoursToZero,
        grossWidth: expenseBase ? Math.round((gross / expenseBase) * 100) : 0,
        upkeepWidth: expenseBase ? Math.round((upkeepAbs / expenseBase) * 100) : 0,
        scientistsWidth: expenseBase ? Math.round((scientistsAbs / expenseBase) * 100) : 0,
      };
    },

    // ── Gold Modal ──

    goldInsights() {
      const cards = this.kpiCards().map((c) => this.enrichCardMetrics(c));
      const negative = cards.filter((c) => c.income < 0);
      const delta24 = cards.reduce((sum, c) => sum + c.delta24, 0);
      const critical = negative
        .filter((c) => c.hoursToZero !== null)
        .sort((a, b) => a.hoursToZero - b.hoursToZero)[0];
      return {
        delta24,
        negativeCount: negative.length,
        criticalName: critical ? critical.player : 'Nenhuma',
        criticalHours: critical ? critical.hoursToZero : null,
        criticalLabel: critical ? ('Zera em ' + this.fmtHours(critical.hoursToZero)) : 'Sem risco imediato',
      };
    },

    topGoldAccounts() {
      const totalGold = this.kpi.gold || 0;
      return this.kpiCards()
        .map((c) => this.enrichCardMetrics(c))
        .sort((a, b) => b.gold - a.gold)
        .map((c) => ({
          ...c,
          goldShare: totalGold > 0 ? Math.round((c.gold / totalGold) * 100) : 0,
        }));
    },

    goldRiskAccounts() {
      return this.topGoldAccounts()
        .filter((c) => c.income < 0)
        .sort((a, b) => {
          if (a.hoursToZero === null) return 1;
          if (b.hoursToZero === null) return -1;
          return a.hoursToZero - b.hoursToZero;
        })
        .slice(0, 5);
    },

    // ── Income Modal ──

    incomeRanking(direction = 'desc') {
      const cards = this.kpiCards().map((c) => this.enrichCardMetrics(c));
      const maxAbsIncome = Math.max(...cards.map((c) => Math.abs(c.income || 0)), 1);
      const ranked = cards.map((c) => ({
        ...c,
        incomeWidth: Math.round((Math.abs(c.income || 0) / maxAbsIncome) * 100),
      }));
      return ranked.sort((a, b) => (direction === 'asc' ? a.income - b.income : b.income - a.income));
    },

    topIncomeAccounts() {
      return this.incomeRanking('desc').slice(0, 5);
    },

    negativeIncomeAccounts() {
      return this.incomeRanking('asc').filter((c) => c.income < 0).slice(0, 5);
    },

    incomeInsights() {
      const cards = this.kpiCards().map((c) => this.enrichCardMetrics(c));
      return {
        delta24: cards.reduce((sum, c) => sum + c.delta24, 0),
        positiveCount: cards.filter((c) => c.income >= 0).length,
        negativeCount: cards.filter((c) => c.income < 0).length,
      };
    },

    // ── Resources Modal ──

    resourceAccounts() {
      const wantedNode = String(this.filterNode || '');
      const wantedAccount = String(this.filterAccount || '');
      const wantedServer = String(this.filterServer || '');
      const wantedCity = this.normalize(this.filterCity);

      if (!Array.isArray(this.resourceModalData) || !this.resourceModalData.length) {
        const rows = this.loadResourceData ? this.loadResourceData() : [];   // N-319: the block may have arrived after init
        if (rows.length || !Array.isArray(this.resourceModalData)) this.resourceModalData = rows;
      }
      return this.resourceModalData
        .filter((account) => {
          const matchNode = !wantedNode || String(account.node_id || '') === wantedNode;
          const matchAccount = !wantedAccount || String(account.account_id || '') === wantedAccount;
          const matchServer = !wantedServer || String(account.game_account_id || '') === wantedServer;
          const cityNames = (account.city_names || []).map((name) => this.normalize(name));
          const matchCity = !wantedCity || cityNames.includes(wantedCity);
          return matchNode && matchAccount && matchServer && matchCity;
        })
        .map((account) => {
          const filteredCities = !wantedCity
            ? (account.cities || [])
            : (account.cities || []).filter((city) => this.normalize(city.name) === wantedCity);
          return {
            ...account,
            cities: filteredCities,
          };
        });
    },

    resourceSummary() {
      const accounts = this.resourceAccounts();
      const cities = accounts.flatMap((account) => account.cities || []);
      return {
        totalResources: accounts.reduce((sum, account) => sum + Number(account.resources || 0), 0),
        totalWine: accounts.reduce((sum, account) => sum + Number(account.totals?.wine || 0), 0),
        nearFullCities: cities.filter((city) => Number(city.cap_pct || 0) >= 85).length,
        wineRiskCities: cities.filter((city) => city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 72).length,
        trackedCities: cities.length,
      };
    },

    resourceTypeBreakdown() {
      const accounts = this.resourceAccounts();
      const totals = { wood: 0, wine: 0, marble: 0, crystal: 0, sulfur: 0 };
      accounts.forEach((account) => {
        totals.wood += Number(account.totals?.wood || 0);
        totals.wine += Number(account.totals?.wine || 0);
        totals.marble += Number(account.totals?.marble || 0);
        totals.crystal += Number(account.totals?.crystal || 0);
        totals.sulfur += Number(account.totals?.sulfur || 0);
      });
      const grandTotal = Object.values(totals).reduce((sum, value) => sum + value, 0);
      return [
        { key: 'wood', label: 'Madeira', short: 'Madeira', icon: '/static/game/resources/icon_wood.png', color: '#8c6335', value: totals.wood },
        { key: 'wine', label: 'Vinho', short: 'Vinho', icon: '/static/game/resources/icon_wine.png', color: '#8f3c44', value: totals.wine },
        { key: 'marble', label: 'Mármore', short: 'Mármore', icon: '/static/game/resources/icon_marble.png', color: '#7e7e86', value: totals.marble },
        { key: 'crystal', label: 'Cristal', short: 'Cristal', icon: '/static/game/resources/icon_glass.png', color: '#3e84a8', value: totals.crystal },
        { key: 'sulfur', label: 'Enxofre', short: 'Enxofre', icon: '/static/game/resources/icon_sulfur.png', color: '#b78c2a', value: totals.sulfur },
      ].map((item) => ({
        ...item,
        share: grandTotal > 0 ? Math.round((item.value / grandTotal) * 100) : 0,
      }));
    },

    resourceAccountRanking() {
      const accounts = this.resourceAccounts();
      const maxResources = Math.max(...accounts.map((account) => Number(account.resources || 0)), 1);
      return accounts
        .map((account) => ({
          ...account,
          resourceWidth: Math.round((Number(account.resources || 0) / maxResources) * 100),
        }))
        .sort((a, b) => Number(b.resources || 0) - Number(a.resources || 0));
    },

    richestResourceCities() {
      return this.resourceAccounts()
        .flatMap((account) => (account.cities || []).map((city) => ({
          ...city,
          player: account.player,
          serverLabel: account.server_label,
        })))
        .sort((a, b) => Number(b.resource_total || 0) - Number(a.resource_total || 0))
        .slice(0, 8);
    },

    criticalResourceCities() {
      return this.resourceAccounts()
        .flatMap((account) => (account.cities || []).map((city) => ({
          ...city,
          player: account.player,
          serverLabel: account.server_label,
          capIcon: (this.resourceTheme.find((resource) => resource.key === city.cap_key) || {}).icon || '',
          capLabel: (this.resourceTheme.find((resource) => resource.key === city.cap_key) || {}).label || '',
          severity: (Number(city.cap_pct || 0) >= 95 ? 1000 : Number(city.cap_pct || 0))
            + ((city.fill_hours !== null && city.fill_hours !== undefined && Number(city.fill_hours) <= 12) ? 300 - Number(city.fill_hours) : 0)
            + ((city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 24) ? 500 : 0)
            + ((city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 72) ? 200 : 0),
        })))
        .filter((city) => Number(city.cap_pct || 0) >= 85 || (city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 72)
          || (city.fill_hours !== null && city.fill_hours !== undefined && Number(city.fill_hours) <= 12))
        .sort((a, b) => b.severity - a.severity || Number(b.resource_total || 0) - Number(a.resource_total || 0))
        .slice(0, 8);
    },

    // ── Cities Modal ──

    detailAccounts() {
      const wantedNode = String(this.filterNode || '');
      const wantedAccount = String(this.filterAccount || '');
      const wantedServer = String(this.filterServer || '');
      const wantedCity = this.normalize(this.filterCity);

      return (this.accountDetailData || [])
        .filter((account) => {
          const matchNode = !wantedNode || String(account.node_id || '') === wantedNode;
          const matchAccount = !wantedAccount || String(account.account_id || '') === wantedAccount;
          const matchServer = !wantedServer || String(account.game_account_id || '') === wantedServer;
          const cityNames = (account.city_names || []).map((name) => this.normalize(name));
          const matchCity = !wantedCity || cityNames.includes(wantedCity);
          return matchNode && matchAccount && matchServer && matchCity;
        })
        .map((account) => ({
          ...account,
          cities: !wantedCity
            ? (account.cities || [])
            : (account.cities || []).filter((city) => this.normalize(city.name) === wantedCity),
        }));
    },

    citySummary() {
      const accounts = this.detailAccounts();
      const cities = accounts.flatMap((account) => account.cities || []);
      const avgCities = accounts.length ? Math.round((cities.length / accounts.length) * 10) / 10 : 0;
      const lowTransport = accounts.filter((account) => Number(account.free_transporters || 0) <= 0).length;
      const wineRisk = accounts.filter((account) => account.total_wine_hours !== null && account.total_wine_hours !== undefined && Number(account.total_wine_hours) < 72).length;
      return {
        totalCities: cities.length,
        accounts: accounts.length,
        avgCities,
        lowTransport,
        wineRisk,
      };
    },

    cityAccountRanking() {
      const accounts = this.detailAccounts();
      const maxCities = Math.max(...accounts.map((account) => Number(account.city_count || (account.cities || []).length || 0)), 1);
      return accounts
        .map((account) => ({
          ...account,
          cityCountResolved: Number(account.city_count || (account.cities || []).length || 0),
          cityWidth: Math.round((Number(account.city_count || (account.cities || []).length || 0) / maxCities) * 100),
        }))
        .sort((a, b) => b.cityCountResolved - a.cityCountResolved || Number(b.resources || 0) - Number(a.resources || 0));
    },

    cityFocusList() {
      return this.detailAccounts()
        .flatMap((account) => (account.cities || []).map((city) => ({
          ...city,
          player: account.player,
          serverLabel: account.server_label,
          severity: (city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 24 ? 500 : 0)
            + (city.wine_hours !== null && city.wine_hours !== undefined && Number(city.wine_hours) < 72 ? 200 : 0)
            + (Number(city.cap_pct || 0) >= 95 ? 300 : 0)
            + Number(city.troop_total || 0) / 100,
        })))
        .sort((a, b) => b.severity - a.severity || Number(b.resource_total || 0) - Number(a.resource_total || 0))
        .slice(0, 8);
    },

    // ── Troops Modal ──

    troopSummary() {
      const accounts = this.detailAccounts();
      const maxTroops = accounts.reduce((best, account) => {
        if (!best || Number(account.troop_total || 0) > Number(best.troop_total || 0)) return account;
        return best;
      }, null);
      return {
        totalTroops: accounts.reduce((sum, account) => sum + Number(account.troop_total || 0), 0),
        accounts: accounts.length,
        avgPerAccount: accounts.length ? Math.round(accounts.reduce((sum, account) => sum + Number(account.troop_total || 0), 0) / accounts.length) : 0,
        topAccount: maxTroops?.player || 'Nenhuma',
        topTroops: Number(maxTroops?.troop_total || 0),
      };
    },

    // N-101: what the troop modal reads. The modal was written against these names
    // (troopInsights, account.troops/share/uid, unit.count, city.id/troops/resources/wine)
    // and the script only had the older ones, so the modal opened with errors and blanks.
    troopInsights() {
      const summary = this.troopSummary();
      return {
        avg: summary.avgPerAccount,
        topName: summary.topAccount,
        topCount: summary.topTroops,
        visibleCount: summary.accounts,
      };
    },

    troopAccountRanking() {
      const accounts = this.detailAccounts();
      const maxTroops = Math.max(...accounts.map((account) => Number(account.troop_total || 0)), 1);
      const total = accounts.reduce((sum, account) => sum + Number(account.troop_total || 0), 0);
      return accounts
        .map((account) => ({
          ...account,
          uid: account.game_account_id || `${account.account_id}-${account.server_id}-${account.player}`,
          troops: Number(account.troop_total || 0),
          share: total > 0 ? Math.round((Number(account.troop_total || 0) / total) * 100) : 0,
          troopWidth: Math.round((Number(account.troop_total || 0) / maxTroops) * 100),
        }))
        .sort((a, b) => Number(b.troop_total || 0) - Number(a.troop_total || 0));
    },

    troopComposition() {
      const totals = new Map();
      this.detailAccounts().forEach((account) => {
        (account.troop_columns || []).forEach((unit) => {
          const key = unit.name || 'Desconhecida';
          totals.set(key, (totals.get(key) || 0) + Number(unit.total || 0));
        });
      });
      const grand = Array.from(totals.values()).reduce((sum, value) => sum + value, 0);
      return Array.from(totals.entries())
        .map(([name, total]) => ({
          name,
          total,
          count: total,
          share: grand > 0 ? Math.round((total / grand) * 100) : 0,
        }))
        .sort((a, b) => b.total - a.total)
        .slice(0, 8);
    },

    strongestTroopCities() {
      return this.detailAccounts()
        .flatMap((account) => (account.cities || []).map((city, index) => ({
          ...city,
          id: `${account.game_account_id}-${index}`,
          name: `${city.name} (${account.player})`,
          troops: Number(city.troop_total || 0),
          resources: Number(city.resource_total || 0),
          wine: city.wine_hours === null || city.wine_hours === undefined ? 0 : Math.round(Number(city.wine_hours)),
          player: account.player,
          serverLabel: account.server_label,
        })))
        .filter((city) => city.troops > 0)
        .sort((a, b) => b.troops - a.troops)
        .slice(0, 8);
    },

    // ── Ships Modal ──

    shipSummary() {
      const accounts = this.detailAccounts();
      const maxShips = accounts.reduce((best, account) => {
        if (!best || Number(account.ship_total || 0) > Number(best.ship_total || 0)) return account;
        return best;
      }, null);
      return {
        totalShips: accounts.reduce((sum, account) => sum + Number(account.ship_total || 0), 0),
        accounts: accounts.length,
        avgPerAccount: accounts.length ? Math.round(accounts.reduce((sum, account) => sum + Number(account.ship_total || 0), 0) / accounts.length) : 0,
        topAccount: maxShips?.player || 'Nenhuma',
        topShips: Number(maxShips?.ship_total || 0),
        lowTransport: accounts.filter((account) => Number(account.free_transporters || 0) <= 0).length,
      };
    },

    // N-101: same story as the troop modal (shipInsights, account.ships/share/uid,
    // unit.count, city.id/ships/resources/logistics).
    shipInsights() {
      const summary = this.shipSummary();
      const stuck = summary.lowTransport;
      return {
        avg: summary.avgPerAccount,
        topName: summary.topAccount,
        topCount: summary.topShips,
        bottleneckSeverity: stuck > 0 ? 'warn' : 'ok',
        bottleneckLabel: stuck > 0 ? `${stuck} conta${stuck > 1 ? 's' : ''} sem barco livre` : 'Sem gargalo',
      };
    },

    shipAccountRanking() {
      const accounts = this.detailAccounts();
      const maxShips = Math.max(...accounts.map((account) => Number(account.ship_total || 0)), 1);
      const total = accounts.reduce((sum, account) => sum + Number(account.ship_total || 0), 0);
      return accounts
        .map((account) => ({
          ...account,
          uid: account.game_account_id || `${account.account_id}-${account.server_id}-${account.player}`,
          ships: Number(account.ship_total || 0),
          share: total > 0 ? Math.round((Number(account.ship_total || 0) / total) * 100) : 0,
          shipWidth: Math.round((Number(account.ship_total || 0) / maxShips) * 100),
        }))
        .sort((a, b) => Number(b.ship_total || 0) - Number(a.ship_total || 0));
    },

    shipComposition() {
      const totals = new Map();
      this.detailAccounts().forEach((account) => {
        (account.fleet_columns || []).forEach((unit) => {
          const key = unit.name || 'Desconhecida';
          totals.set(key, (totals.get(key) || 0) + Number(unit.total || 0));
        });
      });
      const grand = Array.from(totals.values()).reduce((sum, value) => sum + value, 0);
      return Array.from(totals.entries())
        .map(([name, total]) => ({
          name,
          total,
          count: total,
          share: grand > 0 ? Math.round((total / grand) * 100) : 0,
        }))
        .sort((a, b) => b.total - a.total)
        .slice(0, 8);
    },

    strongestFleetCities() {
      return this.detailAccounts()
        .flatMap((account) => (account.cities || []).map((city, index) => ({
          ...city,
          id: `${account.game_account_id}-${index}`,
          name: `${city.name} (${account.player})`,
          ships: Number(city.fleet_total || 0),
          resources: Number(city.resource_total || 0),
          logistics: `${Number(account.free_transporters || 0)}/${Number(account.max_transporters || 0)} barcos livres`,
          player: account.player,
          serverLabel: account.server_label,
          freeTransporters: account.free_transporters,
          maxTransporters: account.max_transporters,
        })))
        .filter((city) => city.ships > 0)
        .sort((a, b) => b.ships - a.ships)
        .slice(0, 8);
    },

    // ── Production and projection (N-307) ──

    // per resource: stock, net production per hour, cities about to fill it, and (wine) when it runs out
    resourceRates(soonHours = 12) {
      const rates = {};
      this.resourceTheme.forEach((resource) => { rates[resource.key] = { ...resource, stock: 0, net: 0, fillSoon: 0, full: 0, runsOut: null }; });
      this.resourceAccounts().forEach((account) => (account.cities || []).forEach((city) => (city.res || []).forEach(([key, stock, capacity, net, fill]) => {
        const rate = rates[key];
        if (!rate) return;
        rate.stock += Number(stock || 0);
        rate.net += Number(net || 0);
        if (fill === 0 || (capacity > 0 && stock >= capacity)) rate.full += 1;
        else if (fill !== null && fill !== undefined && Number(fill) <= soonHours) rate.fillSoon += 1;
      })));
      Object.values(rates).forEach((rate) => {
        rate.net = Math.round(rate.net);
        if (rate.net < 0 && rate.stock > 0) rate.runsOut = rate.stock / -rate.net;
      });
      return this.resourceTheme.map((resource) => rates[resource.key]);
    },

    resourceRateTotal() {
      return this.resourceRates().reduce((sum, rate) => sum + rate.net, 0);
    },

    // cities with a warehouse that is full or fills within `hours` (any resource)
    citiesFillingSoon(hours = 12) {
      let count = 0;
      this.resourceAccounts().forEach((account) => (account.cities || []).forEach((city) => {
        if ((city.res || []).some(([, stock, capacity, , fill]) => fill === 0 || (capacity > 0 && stock >= capacity)
          || (fill !== null && fill !== undefined && Number(fill) <= hours))) count += 1;
      }));
      return count;
    },

    resourceNote(rate) {
      if (rate.full) return { text: `${rate.full} ${rate.full === 1 ? 'cidade cheia' : 'cidades cheias'}`, cls: 'gm-text-negative' };
      if (rate.fillSoon) return { text: `${rate.fillSoon} ${rate.fillSoon === 1 ? 'cidade enche' : 'cidades enchem'} < 12h`, cls: 'gm-text-warning' };
      if (rate.runsOut !== null) return { text: `acaba em ${this.fmtHours(rate.runsOut)}`, cls: rate.runsOut < 72 ? 'gm-text-negative' : 'gm-text-warning' };
      return { text: '', cls: '' };
    },

    // stock of one resource `hours` from now: each city at its own pace, never past its warehouse nor below zero
    projectResource(key, hours) {
      let total = 0;
      this.resourceAccounts().forEach((account) => (account.cities || []).forEach((city) => (city.res || []).forEach(([resKey, stock, capacity, net]) => {
        if (resKey !== key) return;
        let value = Number(stock || 0) + Number(net || 0) * hours;
        if (capacity > 0) value = Math.min(value, Math.max(capacity, Number(stock || 0)));
        total += Math.max(value, 0);
      })));
      return total;
    },

    projectGold(hours) {
      return this.kpiCards().reduce((sum, card) => sum + Math.max(card.gold + card.income * hours, 0), 0);
    },

    // the hours the loaded history covers (the "period")
    historyHours() {
      const card = this.kpiCards().find((item) => (this.historyMap[String(item.gameAccountId)] || []).length > 1);
      if (!card) return 0;
      const points = this.historyMap[String(card.gameAccountId)];
      return (Date.parse(points[points.length - 1].captured_at) - Date.parse(points[0].captured_at)) / 3600000;
    },

    // what the current pace would have made in the period, what really came in, and the difference (what was spent)
    flowOf(metric, perHour) {
      const state = this.historyState(metric);
      const hours = this.historyHours();
      if (!state.available || hours <= 0) return null;
      const expected = Math.round(perHour * hours);
      const entered = state.delta;
      return { expected, entered, spent: Math.max(expected - entered, 0), hours };
    },

    resourceFlows() {
      return this.resourceRates().map((rate) => ({ ...rate, flow: this.flowOf(rate.key, rate.net) }));
    },

    goldFlow() {
      return this.flowOf('gold', this.kpi.income);
    },

    // ── Score Modal (N-306) ──

    // the parts of one card: the game's total is a little more than the three, the rest is "Outros"
    scoreSplit(card) {
      const total = Number(card.score || 0);
      const building = Number(card.scoreBuilding || 0);
      const research = Number(card.scoreResearch || 0);
      const army = Number(card.scoreArmy || 0);
      return { score: total, score_building: building, score_research: research, score_army: army,
               score_other: Math.max(total - building - research - army, 0) };
    },

    scoreSummary() {
      const cards = this.kpiCards().filter((card) => card.score > 0);
      const sums = { score: 0, score_building: 0, score_research: 0, score_army: 0, score_other: 0 };
      cards.forEach((card) => {
        const split = this.scoreSplit(card);
        Object.keys(sums).forEach((key) => { sums[key] += split[key]; });
      });
      const growth = this.scoreGrowth();
      const parts = this.scoreParts.map((part) => ({
        ...part,
        value: sums[part.key],
        share: sums.score > 0 ? (sums[part.key] / sums.score) * 100 : 0,
        delta: growth[part.key],
      }));
      const ranked = cards.filter((card) => card.scorePlace > 0).sort((a, b) => a.scorePlace - b.scorePlace);
      return {
        total: sums.score,
        accounts: cards.length,
        missing: this.kpiCards().length - cards.length,
        parts,
        delta: growth.score,
        best: ranked[0] || null,
      };
    },

    // how much each part moved over the chosen period (first and last point of the history, the accounts in the filter)
    scoreGrowth() {
      const out = { score: null, score_building: null, score_research: null, score_army: null, score_other: null };
      if (!this.historyLoaded) return out;
      let found = false;
      const first = { score: 0, score_building: 0, score_research: 0, score_army: 0 };
      const last = { ...first };
      this.kpiCards().forEach((card) => {
        const points = (this.historyMap[String(card.gameAccountId)] || []).filter((point) => Number(point.score || 0) > 0);
        if (!points.length) return;
        found = true;
        Object.keys(first).forEach((key) => {
          first[key] += Number(points[0][key] || 0);
          last[key] += Number(points[points.length - 1][key] || 0);
        });
      });
      if (!found) return out;
      Object.keys(first).forEach((key) => { out[key] = last[key] - first[key]; });
      out.score_other = (last.score - last.score_building - last.score_research - last.score_army)
        - (first.score - first.score_building - first.score_research - first.score_army);
      return out;
    },

    scoreAccountRanking() {
      const cards = this.kpiCards().filter((card) => card.score > 0);
      const top = Math.max(...cards.map((card) => card.score), 1);
      return cards
        .map((card) => {
          const split = this.scoreSplit(card);
          const points = (this.historyMap[String(card.gameAccountId)] || []).filter((point) => Number(point.score || 0) > 0);
          return {
            uid: card.uid,
            player: card.player,
            server: card.serverLabel,
            score: card.score,
            place: card.scorePlace,
            placeDelta: points.length && card.scorePlace && points[0].score_place ? Number(points[0].score_place) - card.scorePlace : 0,
            delta: points.length ? card.score - Number(points[0].score || 0) : null,
            width: Math.round((card.score / top) * 100),
            bars: this.scoreParts.map((part) => ({
              key: part.key, color: part.color, label: part.label, value: split[part.key],
              width: card.score > 0 ? (split[part.key] / card.score) * 100 : 0,
            })),
          };
        })
        .sort((a, b) => b.score - a.score);
    },
  };
}
