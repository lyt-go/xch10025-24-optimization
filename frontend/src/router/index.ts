import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import CrossLinks from '@/views/CrossLinks.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import RecoveryWorkbench from '@/views/RecoveryWorkbench.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/cross-links', name: 'crossLinks', component: CrossLinks },
    { path: '/recovery-workbench', name: 'recoveryWorkbench', component: RecoveryWorkbench },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router