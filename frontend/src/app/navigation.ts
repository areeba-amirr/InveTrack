import {
  AlertTriangle,
  ArrowLeftRight,
  BadgeCheck,
  BarChart3,
  Bell,
  Boxes,
  ClipboardCheck,
  CloudOff,
  Database,
  MonitorSmartphone,
  ClipboardList,
  Container,
  Factory,
  Gauge,
  FileCheck2,
  FileClock,
  FileText,
  Hourglass,
  KeyRound,
  Layers,
  LayoutDashboard,
  type LucideIcon,
  ListChecks,
  Lock,
  MapPinned,
  Medal,
  Package,
  PackageCheck,
  PackageOpen,
  PieChart,
  RefreshCw,
  Route,
  Scale,
  ScanBarcode,
  Search,
  ShieldAlert,
  ShieldCheck,
  ShoppingCart,
  SlidersHorizontal,
  TableProperties,
  Trash2,
  Truck,
  Users,
  Warehouse,
} from 'lucide-react'

export interface NavItem {
  title: string
  path: string
  icon: LucideIcon
  /** Delivery phase in which the module becomes available. */
  phase: number
  description: string
  /** Read permission needed to see the item (UI only; the API enforces access). */
  permission?: string
}

export interface NavGroup {
  label: string
  items: NavItem[]
}

/** Current delivery phase: modules with a later phase render a placeholder. */
export const CURRENT_PHASE = 7

/** Grouped in workflow order: Supplier → Receiving → Stock → Sales → Insight → Admin. */
export const NAV_GROUPS: NavGroup[] = [
  {
    label: 'Overview',
    items: [
      { title: 'Dashboard', path: '/', icon: LayoutDashboard, phase: 0, description: 'Operational overview' },
      { title: 'Scan Batch', path: '/scan', icon: ScanBarcode, phase: 3, description: 'Scan or type a batch code to look it up', permission: 'batches.read' },
    ],
  },
  {
    label: 'Inbound',
    items: [
      { title: 'Purchase Orders', path: '/purchase-orders', icon: ClipboardList, phase: 2, description: 'Orders placed with suppliers. Creating a PO does not change inventory.', permission: 'purchase_orders.read' },
      { title: 'PO Approvals', path: '/purchase-orders/approvals', icon: FileCheck2, phase: 2, description: 'Purchase orders waiting for approval', permission: 'purchase_orders.approve' },
      { title: 'Goods Receiving', path: '/receiving', icon: PackageCheck, phase: 2, description: 'Record actual crates and weights received against a PO', permission: 'goods_receipts.read' },
      { title: 'Receiving Verification', path: '/receiving/verification', icon: BadgeCheck, phase: 2, description: 'Submitted receiving notes awaiting verification', permission: 'goods_receipts.verify' },
      { title: 'Quality Control', path: '/quality', icon: ClipboardCheck, phase: 3, description: 'Inspect received goods and grade into A / B / C / Rejected', permission: 'quality.read' },
      { title: 'Pending Inspections', path: '/quality/pending', icon: ClipboardList, phase: 3, description: 'Verified deliveries awaiting inspection', permission: 'quality.read' },
      { title: 'Batches', path: '/batches', icon: Layers, phase: 3, description: 'Batch / lot tracking, labels and traceability', permission: 'batches.read' },
    ],
  },
  {
    label: 'Inventory',
    items: [
      { title: 'Inventory Dashboard', path: '/inventory', icon: PieChart, phase: 4, description: 'Stock buckets, groupings and work queues', permission: 'inventory.read' },
      { title: 'Stock Overview', path: '/inventory/overview', icon: Boxes, phase: 3, description: 'Balances with filters by warehouse, product, grade and location', permission: 'inventory.read' },
      { title: 'Stock by Location', path: '/inventory/locations', icon: TableProperties, phase: 4, description: 'Zones, racks and bins with their stock', permission: 'inventory.read' },
      { title: 'Putaway', path: '/putaway', icon: PackageOpen, phase: 3, description: 'Place inspected batches into bins or quarantine', permission: 'batches.read' },
      { title: 'Quarantine', path: '/inventory/quarantine', icon: ShieldAlert, phase: 3, description: 'Rejected, non-saleable stock', permission: 'inventory.read' },
      { title: 'Movements', path: '/movements', icon: FileClock, phase: 4, description: 'Append-only stock ledger', permission: 'inventory.read' },
    ],
  },
  {
    label: 'Stock Control',
    items: [
      { title: 'Transfers', path: '/transfers', icon: ArrowLeftRight, phase: 4, description: 'Move stock between bins, zones and warehouses', permission: 'inventory.read' },
      { title: 'Adjustments', path: '/adjustments', icon: Scale, phase: 4, description: 'Approved stock corrections', permission: 'inventory.read' },
      { title: 'Stock Counts', path: '/stock-counts', icon: ListChecks, phase: 4, description: 'Physical counts and reconciliation', permission: 'inventory.read' },
      { title: 'Wastage', path: '/wastage', icon: Trash2, phase: 4, description: 'Spoilage, damage and handling losses', permission: 'inventory.read' },
    ],
  },
  {
    label: 'Outbound',
    items: [
      { title: 'Sales Dashboard', path: '/sales', icon: Gauge, phase: 5, description: 'Order pipeline and outbound work queues', permission: 'sales_orders.read' },
      { title: 'Sales Orders', path: '/sales-orders', icon: ShoppingCart, phase: 5, description: 'Customer orders and confirmation', permission: 'sales_orders.read' },
      { title: 'Stock Availability', path: '/availability', icon: Search, phase: 5, description: 'Allocatable stock in FEFO / FIFO order', permission: 'stock.availability' },
      { title: 'Reservations', path: '/reservations', icon: Lock, phase: 5, description: 'Stock set aside for confirmed orders', permission: 'sales_orders.read' },
      { title: 'Picking', path: '/picking', icon: ListChecks, phase: 5, description: 'Scan-verified picking tasks', permission: 'picking.read' },
      { title: 'Picking Exceptions', path: '/picking/exceptions', icon: AlertTriangle, phase: 5, description: 'Shortages and discrepancies for review', permission: 'picking.read' },
      { title: 'Dispatch', path: '/dispatches', icon: Truck, phase: 5, description: 'Dispatch picked stock to customers', permission: 'sales_orders.read' },
      { title: 'Traceability', path: '/traceability', icon: Route, phase: 5, description: 'Batch → customer forward traceability', permission: 'traceability.read' },
    ],
  },
  {
    label: 'Insight',
    items: [
      { title: 'Analytics', path: '/analytics', icon: BarChart3, phase: 6, description: 'Distribution, movement trends and valuation', permission: 'analytics.read' },
      { title: 'Expiry Monitoring', path: '/expiry', icon: Hourglass, phase: 6, description: 'Batches by expiry class', permission: 'analytics.read' },
      { title: 'Alerts', path: '/alerts', icon: Bell, phase: 6, description: 'Alerts raised from configured rules', permission: 'alerts.read' },
      { title: 'Alert Rules', path: '/alerts/rules', icon: SlidersHorizontal, phase: 6, description: 'Thresholds and severities', permission: 'alerts.read' },
      { title: 'Reports', path: '/reports', icon: FileText, phase: 6, description: 'Operational reports with CSV / PDF export', permission: 'reports.read' },
    ],
  },
  {
    label: 'Offline Work',
    items: [
      { title: 'Sync Center', path: '/sync', icon: RefreshCw, phase: 7, description: 'Offline queue, synchronization history and conflicts', permission: 'offline.use' },
      { title: 'Offline Data', path: '/offline/data', icon: Database, phase: 7, description: 'Data downloaded to this device', permission: 'offline.use' },
      { title: 'Offline Receiving', path: '/offline/receiving', icon: CloudOff, phase: 7, description: 'Record deliveries without a connection', permission: 'goods_receipts.manage' },
      { title: 'Offline Inspection', path: '/offline/inspection', icon: CloudOff, phase: 7, description: 'Grade delivery lines without a connection', permission: 'quality.inspect' },
      { title: 'Offline Putaway', path: '/offline/putaway', icon: CloudOff, phase: 7, description: 'Put away batches without a connection', permission: 'putaway.manage' },
      { title: 'Offline Picking', path: '/offline/picking', icon: CloudOff, phase: 7, description: 'Scan and pick without a connection', permission: 'picking.complete' },
      { title: 'Offline Dispatch', path: '/offline/dispatch', icon: CloudOff, phase: 7, description: 'Prepare dispatch requests without a connection', permission: 'dispatch.confirm' },
    ],
  },
  {
    label: 'Master Data',
    items: [
      { title: 'Products', path: '/products', icon: Package, phase: 1, description: 'Products and categories', permission: 'products.read' },
      { title: 'Product Grades', path: '/grades', icon: Medal, phase: 1, description: 'Quality grades', permission: 'grades.read' },
      { title: 'Shelf Life', path: '/shelf-life', icon: Hourglass, phase: 1, description: 'Estimated shelf-life configuration', permission: 'shelf_life.read' },
      { title: 'Crate Types', path: '/crate-types', icon: Container, phase: 1, description: 'Crate types and tare weights', permission: 'crate_types.read' },
      { title: 'Suppliers', path: '/suppliers', icon: Factory, phase: 1, description: 'Supplier directory', permission: 'suppliers.read' },
      { title: 'Customers', path: '/customers', icon: Users, phase: 1, description: 'Customer directory', permission: 'customers.read' },
      { title: 'Warehouses', path: '/warehouses', icon: Warehouse, phase: 1, description: 'Warehouses', permission: 'warehouses.read' },
      { title: 'Locations', path: '/locations', icon: MapPinned, phase: 1, description: 'Zones, racks and bins', permission: 'locations.read' },
    ],
  },
  {
    label: 'Administration',
    items: [
      { title: 'Users', path: '/users', icon: KeyRound, phase: 1, description: 'User accounts and warehouse access', permission: 'users.read' },
      { title: 'Roles & Permissions', path: '/roles', icon: ShieldCheck, phase: 1, description: 'Role-based access control', permission: 'roles.read' },
      { title: 'Audit Log', path: '/audit', icon: FileClock, phase: 1, description: 'Who changed what, and when', permission: 'audit.read' },
      { title: 'Devices', path: '/devices', icon: MonitorSmartphone, phase: 7, description: 'Browsers registered for offline work', permission: 'devices.manage' },
    ],
  },
]

export const ALL_NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items)

function matches(item: NavItem, pathname: string): boolean {
  return item.path === '/' ? pathname === '/' : pathname === item.path || pathname.startsWith(`${item.path}/`)
}

/** Resolve the nav entry (and its group label) for a URL path: the most specific match wins,
 *  so /purchase-orders/approvals highlights "PO Approvals", not "Purchase Orders". */
export function findNavItem(pathname: string): { item: NavItem; group: string } | null {
  let best: { item: NavItem; group: string } | null = null
  for (const group of NAV_GROUPS) {
    for (const item of group.items) {
      if (matches(item, pathname) && (!best || item.path.length > best.item.path.length)) best = { item, group: group.label }
    }
  }
  return best
}

export function isNavItemActive(item: NavItem, pathname: string): boolean {
  return findNavItem(pathname)?.item === item
}

/** Groups filtered to what the user may see; empty groups are dropped. */
export function visibleGroups(can: (p: string) => boolean): NavGroup[] {
  return NAV_GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => !i.permission || can(i.permission)) })).filter(
    (g) => g.items.length > 0,
  )
}
