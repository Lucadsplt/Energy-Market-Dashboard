// Onglet Météo : températures prévues et consommation de gaz et d'électricité attendue
(() => {
    const court = iso => new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "short" });
    const long = iso => new Date(iso + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });
    const nombre = v => Math.round(v).toLocaleString("fr-FR");
    const moyenne = t => t.reduce((a, b) => a + b, 0) / t.length;

    function graphe(id, labels, datasets, unite, legende = true) {
        new Chart(document.getElementById(id), {
            type: "line",
            data: { labels, datasets: datasets.map(d => ({ pointRadius: 0, borderWidth: 2, tension: 0.25, ...d })) },
            options: {
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                plugins: {
                    legend: { display: legende, labels: { boxWidth: 12, filter: l => !!l.text } },
                    tooltip: { callbacks: { label: c => ` ${c.dataset.label || "Borne"} : ${c.parsed.y.toLocaleString("fr-FR")} ${unite}` } },
                },
                scales: {
                    x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8 } },
                    y: { grid: { color: "#e8e7e1" }, ticks: { callback: v => v.toLocaleString("fr-FR") } },
                },
            },
        });
    }

    function dessiner(d) {
        // on n'affiche que les jours à venir, même si le fichier a un ou deux jours
        const aujourdhui = new Date().toLocaleDateString("fr-CA");
        const i = Math.max(0, d.dates.findIndex(j => j >= aujourdhui));
        const reste = t => t.slice(i);
        const jours = reste(d.dates), labels = jours.map(court);

        graphe("graphique-temperature", labels, [
            { label: "Prévue", data: reste(d.temperature), borderColor: "#c0392b" },
            { label: "Habituelle à ces dates (depuis 2022)", data: reste(d.temperature_habituelle), borderColor: "#8b948e", borderDash: [5, 4] },
        ], "°C");

        [["gaz", "#3b6fb6", "rgba(59,111,182,0.14)"], ["elec", "#b7791f", "rgba(183,121,31,0.14)"]].forEach(([e, couleur, fond]) => {
            const p = d[e].prevision, f = d[e].fiabilite;
            graphe("graphique-conso-" + e, labels, [
                { label: "Prévision", data: reste(p.valeur), borderColor: couleur },
                { label: "8 fois sur 10 entre ces bornes", data: reste(p.haut), borderColor: "transparent", backgroundColor: fond, fill: "+1" },
                { label: "", data: reste(p.bas), borderColor: "transparent" },
            ], "GWh");
            graphe("graphique-fiabilite-" + e, f.courbe.dates.map(court), [
                { label: "Réel", data: f.courbe.reel, borderColor: "#1a1f1c", borderWidth: 1.2, tension: 0 },
                { label: "Modèle", data: f.courbe.prevu, borderColor: couleur, borderWidth: 1.2, tension: 0 },
            ], "GWh");
        });

        // phrase de lecture : les 7 prochains jours comparés aux températures habituelles
        const n = Math.min(7, jours.length);
        const prevue = moyenne(reste(d.temperature).slice(0, n));
        const habituelle = moyenne(reste(d.temperature_habituelle).slice(0, n));
        const ecart = prevue - habituelle;
        const temps = Math.abs(ecart) < 0.8 ? "proches des valeurs habituelles"
            : `${Math.abs(ecart).toFixed(1).replace(".", ",")} °C ${ecart > 0 ? "au-dessus" : "au-dessous"} des valeurs habituelles`;
        const effet = Math.abs(ecart) < 0.8 ? "La météo ne pousse la demande ni à la hausse ni à la baisse."
            : `La demande de chauffage devrait donc être ${ecart > 0 ? "plus faible" : "plus forte"} qu'à l'ordinaire.`;
        document.getElementById("meteo-lecture").textContent =
            `Sur les ${n} prochains jours, les températures sont attendues ${temps} (${prevue.toFixed(1).replace(".", ",")} °C en moyenne). ${effet} `
            + `Consommation prévue : environ ${nombre(moyenne(reste(d.gaz.prevision.valeur).slice(0, n)))} GWh de gaz et `
            + `${nombre(moyenne(reste(d.elec.prevision.valeur).slice(0, n)))} GWh d'électricité par jour.`;

        const ligne = (nom, f) => `<tr><td>${nom}</td><td><b>${f.erreur_modele.toLocaleString("fr-FR")} %</b></td>`
            + `<td>${f.erreur_sans_meteo.toLocaleString("fr-FR")} %</td><td>${f.erreur_annee_precedente.toLocaleString("fr-FR")} %</td></tr>`;
        document.getElementById("table-fiabilite").innerHTML =
            "<tr><th>Erreur moyenne par jour</th><th>Modèle avec météo</th><th>Même modèle sans météo</th><th>Même jour un an avant</th></tr>"
            + ligne("Gaz", d.gaz.fiabilite) + ligne("Électricité", d.elec.fiabilite);
        document.getElementById("fiabilite-periode").textContent =
            `Test du ${long(d.gaz.fiabilite.debut_test)} au ${long(d.gaz.fiabilite.fin_test)}.`;
        document.getElementById("meteo-fraicheur").textContent =
            `Données de consommation publiées jusqu'au ${long(d.fin_donnees_conso)}. Un degré de moins sous 16 °C ajoute environ `
            + `${nombre(d.gaz.prevision.par_degre)} GWh de gaz et ${nombre(d.elec.prevision.par_degre)} GWh d'électricité par jour.`;
    }

    window.addEventListener("load", () => {
        fetch("data/meteo.json")
            .then(r => r.json())
            .then(dessiner)
            .catch(e => {
                console.error("Météo :", e);
                document.getElementById("meteo-lecture").textContent = "Les données météo n'ont pas pu être chargées.";
            });
    });
})();
