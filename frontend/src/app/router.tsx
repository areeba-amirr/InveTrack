import { lazy } from 'react'
import { createBrowserRouter, type RouteObject } from 'react-router'

import { AppLayout } from '@/app/layout/AppLayout'
import { ALL_NAV_ITEMS, CURRENT_PHASE } from '@/app/navigation'
import { ModulePlaceholder } from '@/components/ModulePlaceholder'
import { NotFoundPage } from '@/components/NotFoundPage'
import { RequireAuth } from '@/components/RequireAuth'
import { LoginPage } from '@/features/auth/LoginPage'

// Feature pages are code-split: each chunk loads on first visit.
// `any` here only widens the constraint; each page keeps its real prop types via C.
function page<K extends string, C extends React.ComponentType<any>>(load: () => Promise<{ [k in K]: C }>, name: K) {
  return lazy(async () => ({ default: (await load())[name] }))
}
// The dashboard is code-split too: it carries the chart library (Recharts).
const DashboardPage = page(() => import('@/features/dashboard/DashboardPage'), 'DashboardPage')
const ProductsPage = page(() => import('@/features/master/products'), 'ProductsPage')
const ShelfLifePage = page(() => import('@/features/master/shelf-life'), 'ShelfLifePage')
const LocationsPage = page(() => import('@/features/master/locations'), 'LocationsPage')
const GradesPage = page(() => import('@/features/master/pages'), 'GradesPage')
const CrateTypesPage = page(() => import('@/features/master/pages'), 'CrateTypesPage')
const SuppliersPage = page(() => import('@/features/master/pages'), 'SuppliersPage')
const CustomersPage = page(() => import('@/features/master/pages'), 'CustomersPage')
const WarehousesPage = page(() => import('@/features/master/pages'), 'WarehousesPage')
const UsersPage = page(() => import('@/features/admin/users'), 'UsersPage')
const RolesPage = page(() => import('@/features/admin/roles'), 'RolesPage')
const AuditPage = page(() => import('@/features/admin/audit'), 'AuditPage')
const POList = page(() => import('@/features/procurement/po-list'), 'PurchaseOrderListPage')
const POForm = page(() => import('@/features/procurement/po-form'), 'PurchaseOrderFormPage')
const PODetail = page(() => import('@/features/procurement/po-detail'), 'PurchaseOrderDetailPage')
const GRNList = page(() => import('@/features/procurement/grn-list'), 'GoodsReceiptListPage')
const GRNForm = page(() => import('@/features/procurement/grn-form'), 'GoodsReceiptFormPage')
const GRNDetail = page(() => import('@/features/procurement/grn-detail'), 'GoodsReceiptDetailPage')
const QualityDashboard = page(() => import('@/features/quality/lists'), 'QualityDashboardPage')
const PendingInspections = page(() => import('@/features/quality/lists'), 'PendingInspectionsPage')
const InspectionList = page(() => import('@/features/quality/lists'), 'InspectionListPage')
const RecordInspection = page(() => import('@/features/quality/inspection'), 'RecordInspectionPage')
const InspectionDetail = page(() => import('@/features/quality/inspection'), 'InspectionDetailPage')
const BatchList = page(() => import('@/features/inventory/batches'), 'BatchListPage')
const BatchDetail = page(() => import('@/features/inventory/batches'), 'BatchDetailPage')
const BatchTrace = page(() => import('@/features/inventory/batches'), 'BatchTracePage')
const LabelPreview = page(() => import('@/features/inventory/batches'), 'LabelPreviewPage')
const PutawayDashboard = page(() => import('@/features/inventory/putaway'), 'PutawayDashboardPage')
const PutawayAssign = page(() => import('@/features/inventory/putaway'), 'PutawayAssignPage')
const InventoryOverview = page(() => import('@/features/inventory/stock'), 'InventoryOverviewPage')
const Quarantine = page(() => import('@/features/inventory/stock'), 'QuarantinePage')
const Scanner = page(() => import('@/features/inventory/stock'), 'ScannerPage')
const InventoryDashboard = page(() => import('@/features/inventory/views'), 'InventoryDashboardPage')
const ProductStock = page(() => import('@/features/inventory/views'), 'ProductStockPage')
const BatchStock = page(() => import('@/features/inventory/views'), 'BatchStockPage')
const LocationStock = page(() => import('@/features/inventory/views'), 'LocationStockPage')
const Movements = page(() => import('@/features/inventory/movements'), 'MovementHistoryPage')
const TransferList = page(() => import('@/features/stock-control/transfers'), 'TransferListPage')
const TransferForm = page(() => import('@/features/stock-control/transfers'), 'TransferFormPage')
const TransferDetail = page(() => import('@/features/stock-control/transfers'), 'TransferDetailPage')
const AdjustmentList = page(() => import('@/features/stock-control/adjustments'), 'AdjustmentListPage')
const AdjustmentCreate = page(() => import('@/features/stock-control/adjustments'), 'AdjustmentCreatePage')
const AdjustmentDetail = page(() => import('@/features/stock-control/adjustments'), 'AdjustmentDetailPage')
const CountList = page(() => import('@/features/stock-control/counts'), 'StockCountListPage')
const CountEntry = page(() => import('@/features/stock-control/counts'), 'StockCountPage')
const CountReview = page(() => import('@/features/stock-control/counts'), 'StockCountReviewPage')
const WastageList = page(() => import('@/features/stock-control/wastage'), 'WastageListPage')
const WastageCreate = page(() => import('@/features/stock-control/wastage'), 'WastageCreatePage')
const WastageDetail = page(() => import('@/features/stock-control/wastage'), 'WastageDetailPage')
const SalesDashboard = page(() => import('@/features/sales/orders'), 'SalesDashboardPage')
const OrderList = page(() => import('@/features/sales/orders'), 'OrderListPage')
const OrderForm = page(() => import('@/features/sales/orders'), 'OrderFormPage')
const OrderDetail = page(() => import('@/features/sales/orders'), 'OrderDetailPage')
const OrderConfirm = page(() => import('@/features/sales/orders'), 'OrderConfirmPage')
const Availability = page(() => import('@/features/sales/allocation'), 'AvailabilityPage')
const Allocation = page(() => import('@/features/sales/allocation'), 'AllocationPage')
const Reservations = page(() => import('@/features/sales/allocation'), 'ReservationsPage')
const PickingDashboard = page(() => import('@/features/sales/picking'), 'PickingDashboardPage')
const PickingTask = page(() => import('@/features/sales/picking'), 'PickingTaskPage')
const PickScan = page(() => import('@/features/sales/picking'), 'PickScanPage')
const PickingExceptions = page(() => import('@/features/sales/picking'), 'PickingExceptionsPage')
const DispatchList = page(() => import('@/features/sales/dispatch'), 'DispatchListPage')
const DispatchCreate = page(() => import('@/features/sales/dispatch'), 'DispatchCreatePage')
const DispatchDetail = page(() => import('@/features/sales/dispatch'), 'DispatchDetailPage')
const Traceability = page(() => import('@/features/sales/trace'), 'TraceabilityPage')
const BatchTraceForward = page(() => import('@/features/sales/trace'), 'BatchTracePage')
const Analytics = page(() => import('@/features/insight/analytics'), 'AnalyticsPage')
const Expiry = page(() => import('@/features/insight/analytics'), 'ExpiryPage')
const Alerts = page(() => import('@/features/insight/alerts'), 'AlertsPage')
const AlertDetail = page(() => import('@/features/insight/alerts'), 'AlertDetailPage')
const AlertRules = page(() => import('@/features/insight/alerts'), 'AlertRulesPage')
const Reports = page(() => import('@/features/insight/reports'), 'ReportsPage')
const ReportView = page(() => import('@/features/insight/reports'), 'ReportViewPage')
const SyncCenter = page(() => import('@/features/offline/sync-center'), 'SyncCenterPage')
const Devices = page(() => import('@/features/offline/sync-center'), 'DevicesPage')
const OfflineData = page(() => import('@/features/offline/work'), 'OfflineDataPage')
const OfflineReceiving = page(() => import('@/features/offline/work'), 'OfflineReceivingPage')
const OfflineInspection = page(() => import('@/features/offline/work'), 'OfflineInspectionPage')
const OfflinePutaway = page(() => import('@/features/offline/work'), 'OfflinePutawayPage')
const OfflinePicking = page(() => import('@/features/offline/work'), 'OfflinePickingPage')
const OfflineDispatch = page(() => import('@/features/offline/work'), 'OfflineDispatchPage')

/** Modules with their own nested routes (list / new / detail / edit / queues). */
const procurementRoutes: RouteObject[] = [
  {
    path: 'purchase-orders',
    children: [
      { index: true, element: <POList /> },
      { path: 'approvals', element: <POList approvals /> },
      { path: 'new', element: <POForm /> },
      { path: ':id', element: <PODetail /> },
      { path: ':id/edit', element: <POForm /> },
    ],
  },
  {
    path: 'receiving',
    children: [
      { index: true, element: <GRNList /> },
      { path: 'verification', element: <GRNList verification /> },
      { path: 'new', element: <GRNForm /> },
      { path: ':id', element: <GRNDetail /> },
      { path: ':id/edit', element: <GRNForm /> },
    ],
  },
]
const qualityRoutes: RouteObject[] = [
  {
    path: 'quality',
    children: [
      { index: true, element: <QualityDashboard /> },
      { path: 'pending', element: <PendingInspections /> },
      { path: 'inspections', element: <InspectionList /> },
      { path: 'inspections/new', element: <RecordInspection /> },
      { path: 'inspections/:id', element: <InspectionDetail /> },
      { path: 'inspections/:id/edit', element: <RecordInspection /> },
    ],
  },
  {
    path: 'batches',
    children: [
      { index: true, element: <BatchList /> },
      { path: 'labels', element: <LabelPreview /> },
      { path: ':id', element: <BatchDetail /> },
      { path: ':id/trace', element: <BatchTrace /> },
    ],
  },
  { path: 'putaway', children: [{ index: true, element: <PutawayDashboard /> }, { path: ':batchId', element: <PutawayAssign /> }] },
  { path: 'scan', element: <Scanner /> },
]
const stockRoutes: RouteObject[] = [
  {
    path: 'inventory',
    children: [
      { index: true, element: <InventoryDashboard /> },
      { path: 'overview', element: <InventoryOverview /> },
      { path: 'quarantine', element: <Quarantine /> },
      { path: 'locations', element: <LocationStock /> },
      { path: 'products/:productId', element: <ProductStock /> },
      { path: 'batches/:id', element: <BatchStock /> },
    ],
  },
  { path: 'movements', element: <Movements /> },
  { path: 'transfers', children: [{ index: true, element: <TransferList /> }, { path: 'new', element: <TransferForm /> }, { path: ':id', element: <TransferDetail /> }, { path: ':id/edit', element: <TransferForm /> }] },
  { path: 'adjustments', children: [{ index: true, element: <AdjustmentList /> }, { path: 'new', element: <AdjustmentCreate /> }, { path: ':id', element: <AdjustmentDetail /> }] },
  { path: 'stock-counts', children: [{ index: true, element: <CountList /> }, { path: ':id', element: <CountEntry /> }, { path: ':id/review', element: <CountReview /> }] },
  { path: 'wastage', children: [{ index: true, element: <WastageList /> }, { path: 'new', element: <WastageCreate /> }, { path: ':id', element: <WastageDetail /> }] },
]
const salesRoutes: RouteObject[] = [
  { path: 'sales', element: <SalesDashboard /> },
  {
    path: 'sales-orders',
    children: [
      { index: true, element: <OrderList /> },
      { path: 'new', element: <OrderForm /> },
      { path: ':id', element: <OrderDetail /> },
      { path: ':id/edit', element: <OrderForm /> },
      { path: ':id/confirm', element: <OrderConfirm /> },
      { path: ':id/allocation', element: <Allocation /> },
    ],
  },
  { path: 'availability', element: <Availability /> },
  { path: 'reservations', element: <Reservations /> },
  {
    path: 'picking',
    children: [
      { index: true, element: <PickingDashboard /> },
      { path: 'exceptions', element: <PickingExceptions /> },
      { path: ':id', element: <PickingTask /> },
      { path: ':id/scan', element: <PickScan /> },
    ],
  },
  { path: 'dispatches', children: [{ index: true, element: <DispatchList /> }, { path: 'new', element: <DispatchCreate /> }, { path: ':id', element: <DispatchDetail /> }] },
  { path: 'traceability', children: [{ index: true, element: <Traceability /> }, { path: 'batches/:id', element: <BatchTraceForward /> }] },
]
const insightRoutes: RouteObject[] = [
  { path: 'analytics', element: <Analytics /> },
  { path: 'expiry', element: <Expiry /> },
  { path: 'alerts', children: [{ index: true, element: <Alerts /> }, { path: 'rules', element: <AlertRules /> }, { path: ':id', element: <AlertDetail /> }] },
  { path: 'reports', children: [{ index: true, element: <Reports /> }, { path: ':key', element: <ReportView /> }] },
]
const NESTED = new Set([
  '/purchase-orders', '/purchase-orders/approvals', '/receiving', '/receiving/verification',
  '/quality', '/quality/pending', '/batches', '/putaway', '/inventory', '/inventory/quarantine', '/scan',
  '/inventory/overview', '/inventory/locations', '/movements', '/transfers', '/adjustments', '/stock-counts', '/wastage',
  '/sales', '/sales-orders', '/availability', '/reservations', '/picking', '/picking/exceptions', '/dispatches', '/traceability',
  '/analytics', '/expiry', '/alerts', '/alerts/rules', '/reports',
])

const PAGES: Record<string, React.ReactNode> = {
  '/products': <ProductsPage />,
  '/grades': <GradesPage />,
  '/shelf-life': <ShelfLifePage />,
  '/crate-types': <CrateTypesPage />,
  '/suppliers': <SuppliersPage />,
  '/customers': <CustomersPage />,
  '/warehouses': <WarehousesPage />,
  '/locations': <LocationsPage />,
  '/users': <UsersPage />,
  '/roles': <RolesPage />,
  '/audit': <AuditPage />,
  '/sync': <SyncCenter />,
  '/devices': <Devices />,
  '/offline/data': <OfflineData />,
  '/offline/receiving': <OfflineReceiving />,
  '/offline/inspection': <OfflineInspection />,
  '/offline/putaway': <OfflinePutaway />,
  '/offline/picking': <OfflinePicking />,
  '/offline/dispatch': <OfflineDispatch />,
}

const moduleRoutes: RouteObject[] = ALL_NAV_ITEMS.filter((i) => i.path !== '/' && !NESTED.has(i.path)).map((item) => ({
  path: item.path.slice(1),
  // Modules from later phases render a placeholder until they are built.
  element: item.phase <= CURRENT_PHASE && PAGES[item.path] ? PAGES[item.path] : <ModulePlaceholder item={item} />,
}))

export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppLayout />,
        children: [{ index: true, element: <DashboardPage /> }, ...procurementRoutes, ...qualityRoutes, ...stockRoutes, ...salesRoutes, ...insightRoutes, ...moduleRoutes, { path: '*', element: <NotFoundPage /> }],
      },
    ],
  },
])
