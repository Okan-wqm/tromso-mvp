// The island of a page's finished charts in the classic look (`{% island "charts" props %}`; core/chartprops.py): the
// growth plan's charts (templates/farm/production_plan.html). The new look draws the same props in its list page
// (ListPage `charts`).
import { Charts } from './ui/Charts.js';
import { mount } from './ui/mount.js';

mount('charts', Charts);
