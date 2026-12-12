// ECharts, tree-shaken to the pieces we use. Imported on demand so pages without charts load faster.
import * as echarts from 'echarts/core';
import { BarChart, LineChart, PieChart, TreemapChart, HeatmapChart, SankeyChart, CustomChart } from 'echarts/charts';
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  VisualMapComponent,
  MarkLineComponent,
  CalendarComponent,
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

echarts.use([
  BarChart,
  LineChart,
  PieChart,
  TreemapChart,
  HeatmapChart,
  SankeyChart,
  CustomChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  VisualMapComponent,
  MarkLineComponent,
  CalendarComponent,
  CanvasRenderer,
]);
export { echarts };
