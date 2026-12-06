import { ResourcePage } from '@/components/resource/ResourcePage'

import { crateTypesConfig, customersConfig, gradesConfig, suppliersConfig, warehousesConfig } from './configs'

export const GradesPage = () => <ResourcePage config={gradesConfig} />
export const CrateTypesPage = () => <ResourcePage config={crateTypesConfig} />
export const SuppliersPage = () => <ResourcePage config={suppliersConfig} />
export const CustomersPage = () => <ResourcePage config={customersConfig} />
export const WarehousesPage = () => <ResourcePage config={warehousesConfig} />
