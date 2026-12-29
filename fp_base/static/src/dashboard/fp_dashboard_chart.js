import { Component, onMounted, onWillStart, onWillUnmount, onWillUpdateProps, useRef } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";

// Cocoa and tangerine, ordered so that neighbours differ in lightness.
const PALETTE = [
    "#64352A", "#FF9440", "#A33A22", "#E8B04A", "#8A5647", "#FFCDA3",
    "#C25A10", "#B08D6E", "#3F1D15", "#D98F6B", "#7A6A3A", "#F0C9A0",
];

export class FpDashboardChart extends Component {
    static template = "fp_base.DashboardChart";

    static props = {
        chart: { type: Object },
    };

    setup() {
        this.chartRef = useRef("chart");
        this.chartInstance = null;
        onWillStart(() => loadBundle("web.chartjs_lib"));
        onMounted(() => this.renderChart(this.props.chart));
        onWillUpdateProps((nextProps) => this.renderChart(nextProps.chart));
        onWillUnmount(() => this.destroyChart());
    }

    destroyChart() {
        if (this.chartInstance) {
            this.chartInstance.destroy();
            this.chartInstance = null;
        }
    }

    renderChart(chartData) {
        this.destroyChart();
        const canvas = this.chartRef.el;
        if (!canvas || typeof Chart === "undefined" || !chartData?.values?.some((value) => value)) {
            return;
        }
        const config = this.getChartConfig(chartData);
        this.chartInstance = new Chart(canvas, config);
    }

    get hasData() {
        return this.props.chart.values.some((value) => value);
    }

    getChartConfig(chartData = this.props.chart) {
        const { type, labels, values } = chartData;
        const round = type === "doughnut";
        const colors = labels.map((_label, index) => PALETTE[index % PALETTE.length]);
        const dataset = round
            ? { data: values, backgroundColor: colors, borderColor: "#fff", borderWidth: 2, hoverOffset: 6 }
            : {
                  data: values,
                  backgroundColor: type === "line" ? "rgba(255, 148, 64, 0.18)" : colors,
                  borderColor: type === "line" ? PALETTE[0] : colors,
                  borderWidth: type === "line" ? 2 : 0,
                  borderRadius: type === "bar" ? 4 : 0,
                  maxBarThickness: 38,
                  fill: type === "line",
                  tension: 0.3,
              };
        return {
            type,
            data: { labels, datasets: [dataset] },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: round,
                        position: "right",
                        labels: { usePointStyle: true, boxWidth: 8, padding: 12 },
                    },
                },
                cutout: round ? "62%" : undefined,
                scales: round
                    ? {}
                    : {
                          y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: "rgba(100, 53, 42, 0.08)" } },
                          x: { grid: { display: false } },
                      },
            },
        };
    }
}
