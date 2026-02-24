import { createRouter, createWebHashHistory } from 'vue-router'

const router = createRouter({
    history: createWebHashHistory(),
    routes: [
        {
            path: '/',
            redirect: '/dashboard',
        },
        {
            path: '/',
            component: () => import('@/layouts/BaseLayout.vue'),
            children: [
                {
                    path: 'dashboard',
                    name: 'Dashboard',
                    component: () => import('@/views/dashboard/DashboardPage.vue'),
                },
                {
                    path: 'pipeline',
                    name: 'Pipeline',
                    component: () => import('@/views/pipeline/PipelinePage.vue'),
                },
                {
                    path: 'strategies',
                    name: 'Strategies',
                    component: () => import('@/views/strategies/StrategiesPage.vue'),
                },
            ],
        },
    ],
})

export default router
