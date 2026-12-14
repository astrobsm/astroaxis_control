import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
import uuid
from sqlalchemy import func

Base = declarative_base()

# Association table for User-Warehouse many-to-many relationship
user_warehouses = sa.Table(
    'user_warehouses',
    Base.metadata,
    sa.Column('user_id', UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True),
    sa.Column('warehouse_id', UUID(as_uuid=True), sa.ForeignKey('warehouses.id', ondelete='CASCADE'), primary_key=True),
    sa.Column('granted_at', sa.TIMESTAMP(timezone=True), server_default=func.now())
)

class User(Base):
    __tablename__ = 'users'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = sa.Column(sa.String(255), unique=True, nullable=False, index=True)
    # Which employee this login belongs to. Nullable: the mapping is made
    # by a person who knows, never inferred from matching names. Until it
    # is set, the marketing module refuses a non-supervisor rather than
    # guessing whose records are theirs.
    staff_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'))
    full_name = sa.Column(sa.String(255), nullable=False)
    hashed_password = sa.Column(sa.String(255), nullable=False)
    role = sa.Column(sa.String(50), nullable=False, default='customer_care')  # admin, sales_staff, marketer, customer_care, production_staff, warehouse_logistics
    is_active = sa.Column(sa.Boolean, default=True)
    is_locked = sa.Column(sa.Boolean, default=False)
    failed_login_attempts = sa.Column(sa.Integer, default=0)
    last_login = sa.Column(sa.TIMESTAMP(timezone=True))
    two_factor_enabled = sa.Column(sa.Boolean, default=False)
    two_factor_secret = sa.Column(sa.String(255))
    phone = sa.Column(sa.String(20))
    department = sa.Column(sa.String(100))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())
    
    # Warehouse access relationship
    accessible_warehouses = relationship("Warehouse", secondary=user_warehouses, back_populates="authorized_users")

class Permission(Base):
    __tablename__ = 'permissions'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = sa.Column(sa.String(100), unique=True, nullable=False)
    display_name = sa.Column(sa.String(255), nullable=False)
    description = sa.Column(sa.Text)
    module = sa.Column(sa.String(50), nullable=False)  # staff, sales, production, inventory, etc.
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships
    user_permissions = relationship("UserPermission", back_populates="permission")

class UserPermission(Base):
    __tablename__ = 'user_permissions'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    permission_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('permissions.id', ondelete='CASCADE'), nullable=False)
    granted_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    granted_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships - explicitly specify foreign_keys to avoid ambiguity
    user = relationship("User", foreign_keys=[user_id])
    permission = relationship("Permission", back_populates="user_permissions")
    granter = relationship("User", foreign_keys=[granted_by])

class Product(Base):
    __tablename__ = 'products'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sku = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    description = sa.Column(sa.Text)
    manufacturer = sa.Column(sa.String(255))
    unit = sa.Column(sa.String(32), nullable=False, default='each')
    reorder_level = sa.Column(sa.Numeric(18,6), default=0)
    cost_price = sa.Column(sa.Numeric(18,2), default=0)
    selling_price = sa.Column(sa.Numeric(18,2), default=0)
    retail_price = sa.Column(sa.Numeric(18,2))
    wholesale_price = sa.Column(sa.Numeric(18,2))
    lead_time_days = sa.Column(sa.Integer, default=0)
    minimum_order_quantity = sa.Column(sa.Numeric(18,6), default=1)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships
    pricing = relationship("ProductPricing", back_populates="product", cascade="all, delete-orphan")

class ProductPricing(Base):
    __tablename__ = 'product_pricing'
    # One price row per unit per product, compared case-insensitively so
    # PACKET and packet cannot both be priced. Live in the database but
    # previously undeclared here -- and it is the constraint the price-list
    # update violated, so a test database built from this metadata could not
    # have reproduced that bug.
    __table_args__ = (
        sa.Index('uq_product_pricing_product_unit',
                 'product_id', sa.text('lower(unit)'), unique=True),
    )
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False, index=True)
    unit = sa.Column(sa.String(50), nullable=False)
    cost_price = sa.Column(sa.Numeric(18,2), nullable=False, default=0)
    retail_price = sa.Column(sa.Numeric(18,2), nullable=False)
    wholesale_price = sa.Column(sa.Numeric(18,2), nullable=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships
    product = relationship("Product", back_populates="pricing")

class RawMaterial(Base):
    __tablename__ = 'raw_materials'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sku = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    manufacturer = sa.Column(sa.String(255))
    unit = sa.Column(sa.String(50), default='kg')
    reorder_level = sa.Column(sa.Numeric(18,6), default=0)
    unit_cost = sa.Column(sa.Numeric(18,2), nullable=False, default=0)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    # These six exist in the live table and app/api/raw_materials.py writes
    # five of them, but they were never declared here -- they were added by
    # ad-hoc scripts rather than a migration. The drift is not cosmetic: any
    # database built from this metadata (Base.metadata.create_all, which the
    # integration tests use) got a raw_materials table WITHOUT them, so the
    # first insert failed with
    #     UndefinedColumnError: column "category" of relation
    #     "raw_materials" does not exist
    # Declared here so the model describes the table that actually exists.
    category = sa.Column(sa.String(100))
    source = sa.Column(sa.String(100))
    uom = sa.Column(sa.String(50))
    reorder_point = sa.Column(sa.Integer)
    rm_id = sa.Column(sa.String(64))
    opening_stock = sa.Column(sa.Numeric(18,6))

class BOM(Base):
    __tablename__ = 'boms'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False, index=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships
    lines = relationship("BOMLine", back_populates="bom")

class BOMLine(Base):
    __tablename__ = 'bom_lines'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    bom_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('boms.id'), nullable=False, index=True)
    raw_material_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('raw_materials.id'), nullable=False)
    qty_per_unit = sa.Column(sa.Numeric(18,6), nullable=False)
    
    # Relationships
    bom = relationship("BOM", back_populates="lines")

class ProductCost(Base):
    __tablename__ = 'product_costs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False, index=True)
    unit_cost = sa.Column(sa.Numeric(18,6), nullable=False)
    effective_date = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class Warehouse(Base):
    __tablename__ = 'warehouses'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    location = sa.Column(sa.String(255))
    manager_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'), nullable=True)
    is_active = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # User access relationship
    authorized_users = relationship("User", secondary=user_warehouses, back_populates="accessible_warehouses")

class ProductBatch(Base):
    """A manufactured or purchased lot. See migration b7890123456a.

    Declared here so a database built from this metadata has the table the
    stock_movements and sales_order_lines foreign keys point at. There is
    deliberately NO quantity-on-hand column: a batch balance is derived by
    summing stock_movements, because a second stored copy of a quantity drifts
    from the first, and the drift is discovered during a recall.
    """
    __tablename__ = 'product_batches'
    __table_args__ = (
        sa.UniqueConstraint('product_id', 'batch_number',
                            name='uq_batch_per_product'),
    )
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'),
                           nullable=False, index=True)
    batch_number = sa.Column(sa.String(64), nullable=False)
    manufactured_on = sa.Column(sa.Date)
    expiry_date = sa.Column(sa.Date)
    status = sa.Column(sa.String(16), nullable=False, default='AVAILABLE')
    status_reason = sa.Column(sa.Text)
    origin = sa.Column(sa.String(16), nullable=False, default='PRODUCTION')
    origin_reference = sa.Column(sa.String(128))
    supplier_name = sa.Column(sa.String(255))
    quantity_produced = sa.Column(sa.Numeric(18, 6))
    notes = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True),
                           server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True),
                           server_default=func.now())


class StockMovement(Base):
    __tablename__ = 'stock_movements'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False, index=True)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), index=True)
    raw_material_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('raw_materials.id'), index=True)
    movement_type = sa.Column(sa.String(32), nullable=False)  # IN, OUT, RETURN, DAMAGE, TRANSFER
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    unit_cost = sa.Column(sa.Numeric(18,6))
    reference = sa.Column(sa.String(255))  # Order number, invoice, etc.
    notes = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    # Which batch this movement was of. NULL for everything that moved before
    # batch recording began (migration b7890123456a) -- nothing is backfilled,
    # because inventing a batch number would be fabricating a traceability
    # record. app.services.batches derives every batch balance from this column.
    batch_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('product_batches.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class StockLevel(Base):
    __tablename__ = 'stock_levels'
    # One balance row per (warehouse, item). Declared here because
    # app.services.inventory upserts with INSERT ... ON CONFLICT against these
    # index names -- a database built from this metadata without them fails
    # with "there is no unique or exclusion constraint matching the ON CONFLICT
    # specification". They exist in the live schema (migration
    # k0123456789j_stock_ledger_integrity); the model simply never said so.
    #
    # Partial, because a row is either a product balance or a raw-material one:
    # a plain two-column unique index would let (warehouse, NULL) repeat, since
    # NULLs never compare equal.
    __table_args__ = (
        sa.Index('uq_stock_levels_wh_product', 'warehouse_id', 'product_id',
                 unique=True,
                 postgresql_where=sa.text('product_id IS NOT NULL')),
        sa.Index('uq_stock_levels_wh_raw_material',
                 'warehouse_id', 'raw_material_id', unique=True,
                 postgresql_where=sa.text('raw_material_id IS NOT NULL')),
    )
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False, index=True)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), index=True)
    raw_material_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('raw_materials.id'), index=True)
    current_stock = sa.Column(sa.Numeric(18,6), nullable=False, default=0)
    reserved_stock = sa.Column(sa.Numeric(18,6), default=0)
    min_stock = sa.Column(sa.Numeric(18,6), default=0)
    max_stock = sa.Column(sa.Numeric(18,6), default=0)
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now())

# Damaged and Returned Stock Models
class DamagedStock(Base):
    __tablename__ = 'damaged_stock'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'))
    raw_material_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('raw_materials.id'))
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    damage_type = sa.Column(sa.String(100), nullable=False)
    damage_reason = sa.Column(sa.Text)
    damage_date = sa.Column(sa.Date, nullable=False, server_default=func.current_date())
    reported_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'))
    disposal_status = sa.Column(sa.String(50), nullable=False, default='pending')
    disposal_date = sa.Column(sa.Date)
    notes = sa.Column(sa.Text)
    created_at = sa.Column(sa.DateTime, server_default=func.now())

class ReturnedStock(Base):
    __tablename__ = 'returned_stock'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False)
    sales_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('sales_orders.id'))
    customer_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('customers.id'))
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    return_reason = sa.Column(sa.Text, nullable=False)
    return_condition = sa.Column(sa.String(50), nullable=False)
    return_date = sa.Column(sa.Date, nullable=False, server_default=func.current_date())
    refund_status = sa.Column(sa.String(50), nullable=False, default='pending')
    refund_amount = sa.Column(sa.Numeric(18,2))
    processed_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'))
    notes = sa.Column(sa.Text)
    created_at = sa.Column(sa.DateTime, server_default=func.now())
    # Which sale the goods came from, and what they were worth on it. The
    # price is snapshotted, never read from today's price list.
    sales_order_line_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('sales_order_lines.id'))
    unit_price = sa.Column(sa.Numeric(18, 6))
    return_value = sa.Column(sa.Numeric(18, 2))
    # Who took the return in. A user id, because `processed_by` was resolved
    # by matching a staff name and is NULL on almost every live row.
    recorded_by_user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    recorded_by_name = sa.Column(sa.String(255))
    settlement_status = sa.Column(sa.String(32), nullable=False, default='needs_review')
    settled_at = sa.Column(sa.TIMESTAMP(timezone=True))
    refund_approved_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    refund_approved_reason = sa.Column(sa.Text)

# Sales Models
class Customer(Base):
    __tablename__ = 'customers'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    customer_code = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    email = sa.Column(sa.String(255), index=True)
    phone = sa.Column(sa.String(50))
    address = sa.Column(sa.Text)
    credit_limit = sa.Column(sa.Numeric(12,2), default=0)
    is_active = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    # Who registered this customer. Nullable forever: every row that existed
    # before migration r2023456789q has no honest value, and the screen says
    # "not recorded" rather than guessing one.
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'),
                           nullable=True, index=True)
    # Set when this record was absorbed into another by a merge. A row with
    # this set is NOT a customer any more -- its orders, invoices and debts
    # now belong to the survivor -- so it must not appear in any list, be
    # selectable on a new order, or be counted.
    merged_into_id = sa.Column(UUID(as_uuid=True), nullable=True, index=True)
    merged_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=True)
    # Set only when this record was created despite looking like one that
    # already existed. Who said it was different, when, why, and what they
    # were shown at the time.
    duplicate_ack_by = sa.Column(UUID(as_uuid=True), nullable=True)
    duplicate_ack_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=True)
    duplicate_ack_reason = sa.Column(sa.Text, nullable=True)
    duplicate_ack_of = sa.Column(JSONB, nullable=True)

class SalesOrder(Base):
    __tablename__ = 'sales_orders'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_number = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    customer_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('customers.id'), nullable=False, index=True)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=True, index=True)
    status = sa.Column(sa.String(32), nullable=False, default='pending')  # pending, confirmed, production, shipped, delivered, cancelled
    payment_status = sa.Column(sa.String(32), nullable=False, default='unpaid', index=True)  # paid, unpaid, partial
    payment_date = sa.Column(sa.TIMESTAMP(timezone=True))
    order_date = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    required_date = sa.Column(sa.TIMESTAMP(timezone=True))
    total_amount = sa.Column(sa.Numeric(18,2), default=0)
    notes = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    
    # Relationships
    customer = relationship("Customer", foreign_keys=[customer_id])
    warehouse = relationship("Warehouse", foreign_keys=[warehouse_id])
    lines = relationship("SalesOrderLine", back_populates="sales_order")

class SalesOrderLine(Base):
    __tablename__ = 'sales_order_lines'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sales_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('sales_orders.id'), nullable=False, index=True)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False)
    unit = sa.Column(sa.String(50), nullable=True)  # Unit of measure for this line item
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    unit_price = sa.Column(sa.Numeric(18,6), nullable=False)
    line_total = sa.Column(sa.Numeric(18,2), nullable=False)
    # Cost of goods sold, snapshotted when the sale is made. Never recompute
    # these from the current price list: doing so restates the profit of
    # periods already closed and paid out.
    unit_cost = sa.Column(sa.Numeric(18,6))
    cost_total = sa.Column(sa.Numeric(18,2))
    cost_source = sa.Column(sa.String(32))  # wac_warehouse|wac_global|price_list_unit|product_cost_price|unknown|backfill_estimate
    # The batch actually picked for this line. This is what makes a downstream
    # recall possible: without it, "who did we send that batch to" cannot be
    # answered. NULL on lines picked before migration b7890123456a.
    batch_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('product_batches.id'))

    # Relationships
    sales_order = relationship("SalesOrder", back_populates="lines")
    product = relationship("Product", foreign_keys=[product_id])

# Production Models
class ProductionOrder(Base):
    __tablename__ = 'production_orders'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_number = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False, index=True)
    quantity_planned = sa.Column(sa.Numeric(18,6), nullable=False)
    quantity_produced = sa.Column(sa.Numeric(18,6), default=0)
    status = sa.Column(sa.String(20), nullable=False, default='planned')  # planned, in_progress, completed, cancelled
    scheduled_start_date = sa.Column(sa.TIMESTAMP(timezone=True))
    actual_start_date = sa.Column(sa.TIMESTAMP(timezone=True))
    scheduled_end_date = sa.Column(sa.TIMESTAMP(timezone=True))
    actual_end_date = sa.Column(sa.TIMESTAMP(timezone=True))
    priority = sa.Column(sa.Integer, default=5)
    notes = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class ProductionOrderMaterial(Base):
    __tablename__ = 'production_order_materials'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('production_orders.id'), nullable=False, index=True)
    raw_material_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('raw_materials.id'), nullable=False)
    quantity_required = sa.Column(sa.Numeric(18,6), nullable=False)
    quantity_consumed = sa.Column(sa.Numeric(18,6), default=0)
    warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'))

# Staff/Employee Models
class Department(Base):
    __tablename__ = 'departments'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = sa.Column(sa.String(255), nullable=False)
    description = sa.Column(sa.Text)
    manager_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    is_active = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class Employee(Base):
    __tablename__ = 'employees'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_number = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'), index=True)
    first_name = sa.Column(sa.String(128), nullable=False)
    last_name = sa.Column(sa.String(128), nullable=False)
    position = sa.Column(sa.String(128))
    department_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('departments.id'), index=True)
    salary = sa.Column(sa.Numeric(18,2))
    hire_date = sa.Column(sa.Date)
    is_active = sa.Column(sa.Boolean, default=True)
    phone = sa.Column(sa.String(32))
    address = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class WorkLog(Base):
    __tablename__ = 'work_logs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('employees.id'), nullable=False, index=True)
    production_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('production_orders.id'), index=True)
    work_date = sa.Column(sa.Date, nullable=False)
    hours_worked = sa.Column(sa.Numeric(5,2), nullable=False)
    description = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class AuditLog(Base):
    __tablename__ = 'audit_logs'
    __table_args__ = {'extend_existing': True}
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'), index=True)
    action = sa.Column(sa.String(255), nullable=False)  # login, logout, create, update, delete, etc.
    module = sa.Column(sa.String(100))
    record_id = sa.Column(sa.String(100))
    ip_address = sa.Column(sa.String(50))
    user_agent = sa.Column(sa.String(500))
    payload = sa.Column(sa.JSON)
    details = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now(), index=True)

# Staff model to match the staff table in database
class Staff(Base):
    __tablename__ = 'staff'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    first_name = sa.Column(sa.String(100), nullable=False)
    last_name = sa.Column(sa.String(100), nullable=False)
    phone = sa.Column(sa.String(20))
    date_of_birth = sa.Column(sa.Date)
    position = sa.Column(sa.String(100))
    payment_mode = sa.Column(sa.String(20))  # 'monthly' or 'hourly'
    hourly_rate = sa.Column(sa.Numeric(10,2), default=0)
    monthly_salary = sa.Column(sa.Numeric(10,2), default=0)  # Keep for backward compatibility
    # Clock-in PIN for attendance (4-digit auto-generated)
    clock_pin = sa.Column(sa.String(4), unique=True, nullable=False, index=True)
    # Bank / payroll account details
    bank_name = sa.Column(sa.String(128))
    bank_account_number = sa.Column(sa.String(64))
    bank_account_name = sa.Column(sa.String(128))
    bank_currency = sa.Column(sa.String(8), default='NGN')
    hire_date = sa.Column(sa.Date)
    is_active = sa.Column(sa.Boolean, default=True)
    # Display only. is_active means "no longer employed"; display_hidden means
    # "keep this name off the lists" and never affects pay -- see
    # app.services.staff_visibility.
    display_hidden = sa.Column(sa.Boolean, default=False, nullable=False)
    hidden_reason = sa.Column(sa.Text)
    hidden_at = sa.Column(sa.TIMESTAMP(timezone=True))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

# Attendance model for timed clock-in / clock-out
class Attendance(Base):
    __tablename__ = 'attendance'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    staff_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'), nullable=False, index=True)
    clock_in = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False)
    clock_out = sa.Column(sa.TIMESTAMP(timezone=True))
    hours_worked = sa.Column(sa.Numeric(6,2), default=0)
    status = sa.Column(sa.String(32), default='open')  # open, completed
    notes = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

# Additional models for existing database tables
class Invoice(Base):
    __tablename__ = 'invoices'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    invoice_number = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    customer_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('customers.id'), nullable=False)
    sales_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('sales_orders.id'))
    invoice_date = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    due_date = sa.Column(sa.TIMESTAMP(timezone=True))
    total_amount = sa.Column(sa.Numeric(18,2), default=0)
    paid_amount = sa.Column(sa.Numeric(18,2), default=0)
    status = sa.Column(sa.String(32), default='pending')  # pending, paid, overdue, cancelled
    notes = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class InvoiceLine(Base):
    __tablename__ = 'invoice_lines'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    invoice_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('invoices.id'), nullable=False)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False)
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    unit_price = sa.Column(sa.Numeric(18,6), nullable=False)
    line_total = sa.Column(sa.Numeric(18,2), nullable=False)
    # Cost snapshot, carried so an invoice stands alone as a document.
    unit_cost = sa.Column(sa.Numeric(18,6))
    cost_total = sa.Column(sa.Numeric(18,2))
    cost_source = sa.Column(sa.String(32))

class Payment(Base):
    __tablename__ = 'payments'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    invoice_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('invoices.id'), nullable=False)
    payment_method = sa.Column(sa.String(50), nullable=False)  # cash, check, bank_transfer, etc.
    amount = sa.Column(sa.Numeric(18,2), nullable=False)
    payment_date = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    reference = sa.Column(sa.String(255))
    notes = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class PayrollEntry(Base):
    __tablename__ = 'payroll_entries'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    staff_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'), nullable=False)
    pay_period_start = sa.Column(sa.Date, nullable=False)
    pay_period_end = sa.Column(sa.Date, nullable=False)
    regular_hours = sa.Column(sa.Numeric(5,2), default=0)
    overtime_hours = sa.Column(sa.Numeric(5,2), default=0)
    gross_pay = sa.Column(sa.Numeric(18,2), nullable=False)
    deductions = sa.Column(sa.Numeric(18,2), default=0)
    net_pay = sa.Column(sa.Numeric(18,2), nullable=False)
    status = sa.Column(sa.String(32), default='draft')  # draft, approved, paid
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class ProductionLaborLog(Base):
    __tablename__ = 'production_labor_logs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    production_order_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('production_orders.id'), nullable=False)
    staff_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('staff.id'), nullable=False)
    work_date = sa.Column(sa.Date, nullable=False)
    hours_worked = sa.Column(sa.Numeric(5,2), nullable=False)
    hourly_rate = sa.Column(sa.Numeric(10,2), nullable=False)
    total_cost = sa.Column(sa.Numeric(18,2), nullable=False)
    description = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class SystemSettings(Base):
    __tablename__ = 'system_settings'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    
    # General Settings
    company_name = sa.Column(sa.String(255), default='ASTRO-ASIX ERP')
    company_logo_url = sa.Column(sa.String(500))
    company_slogan = sa.Column(sa.String(500))
    business_address = sa.Column(sa.Text)
    business_email = sa.Column(sa.String(255))
    business_phone = sa.Column(sa.String(50))
    business_website = sa.Column(sa.String(255))
    
    # Localization
    currency_code = sa.Column(sa.String(10), default='NGN')
    currency_symbol = sa.Column(sa.String(10), default='₦')
    timezone = sa.Column(sa.String(100), default='Africa/Lagos')
    date_format = sa.Column(sa.String(50), default='DD/MM/YYYY')
    time_format = sa.Column(sa.String(50), default='HH:mm:ss')
    number_format = sa.Column(sa.String(50), default='1,234.56')
    default_language = sa.Column(sa.String(10), default='en')
    
    # Tax & Currency
    default_tax_rate = sa.Column(sa.Numeric(5,2), default=7.5)  # VAT in Nigeria
    enable_currency_conversion = sa.Column(sa.Boolean, default=False)
    currency_api_key = sa.Column(sa.String(255))
    
    # Theme
    theme_mode = sa.Column(sa.String(20), default='light')  # light, dark, auto
    primary_color = sa.Column(sa.String(20), default='#3b82f6')
    secondary_color = sa.Column(sa.String(20), default='#6366f1')
    
    # Inventory Settings
    stock_valuation_method = sa.Column(sa.String(50), default='FIFO')  # FIFO, LIFO, Weighted Average
    default_warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'))
    auto_generate_sku = sa.Column(sa.Boolean, default=True)
    sku_prefix = sa.Column(sa.String(20), default='PRD')
    low_stock_alert_threshold = sa.Column(sa.Numeric(18,2), default=10)
    enable_barcode = sa.Column(sa.Boolean, default=True)
    barcode_type = sa.Column(sa.String(50), default='CODE128')
    
    # Procurement Settings
    default_payment_terms = sa.Column(sa.String(100), default='Net 30')
    po_number_prefix = sa.Column(sa.String(20), default='PO')
    po_auto_numbering = sa.Column(sa.Boolean, default=True)
    default_lead_time_days = sa.Column(sa.Integer, default=7)
    
    # Sales Settings
    invoice_prefix = sa.Column(sa.String(20), default='INV')
    invoice_auto_numbering = sa.Column(sa.Boolean, default=True)
    sales_tax_enabled = sa.Column(sa.Boolean, default=True)
    default_discount_type = sa.Column(sa.String(20), default='percentage')  # percentage, fixed
    default_sales_channel = sa.Column(sa.String(50), default='in_store')
    
    # Accounting Settings
    fiscal_year_start_month = sa.Column(sa.Integer, default=1)  # January
    auto_post_invoices = sa.Column(sa.Boolean, default=True)
    auto_post_purchases = sa.Column(sa.Boolean, default=True)
    auto_post_payroll = sa.Column(sa.Boolean, default=False)
    
    # Security Settings
    password_min_length = sa.Column(sa.Integer, default=8)
    password_require_uppercase = sa.Column(sa.Boolean, default=True)
    password_require_lowercase = sa.Column(sa.Boolean, default=True)
    password_require_numbers = sa.Column(sa.Boolean, default=True)
    password_require_special = sa.Column(sa.Boolean, default=True)
    session_timeout_minutes = sa.Column(sa.Integer, default=30)
    max_login_attempts = sa.Column(sa.Integer, default=5)
    enable_2fa = sa.Column(sa.Boolean, default=False)
    enable_ip_whitelist = sa.Column(sa.Boolean, default=False)
    
    # Notifications
    smtp_host = sa.Column(sa.String(255))
    smtp_port = sa.Column(sa.Integer, default=587)
    smtp_username = sa.Column(sa.String(255))
    smtp_password = sa.Column(sa.String(255))
    smtp_use_tls = sa.Column(sa.Boolean, default=True)
    sms_gateway_url = sa.Column(sa.String(500))
    sms_api_key = sa.Column(sa.String(255))
    enable_email_notifications = sa.Column(sa.Boolean, default=True)
    enable_sms_notifications = sa.Column(sa.Boolean, default=False)
    
    # Backup Settings
    auto_backup_enabled = sa.Column(sa.Boolean, default=False)
    backup_frequency = sa.Column(sa.String(50), default='daily')  # daily, weekly, monthly
    backup_time = sa.Column(sa.String(10), default='02:00')
    backup_retention_days = sa.Column(sa.Integer, default=30)
    
    # Module Toggles
    module_hr_enabled = sa.Column(sa.Boolean, default=True)
    module_payroll_enabled = sa.Column(sa.Boolean, default=True)
    module_inventory_enabled = sa.Column(sa.Boolean, default=True)
    module_production_enabled = sa.Column(sa.Boolean, default=True)
    module_sales_enabled = sa.Column(sa.Boolean, default=True)
    module_accounting_enabled = sa.Column(sa.Boolean, default=True)
    module_crm_enabled = sa.Column(sa.Boolean, default=False)
    
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())

class RolePermission(Base):
    __tablename__ = 'role_permissions'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role = sa.Column(sa.String(50), nullable=False, index=True)  # admin, sales_staff, marketer, customer_care, production_staff
    module = sa.Column(sa.String(100), nullable=False)  # staff, products, sales, inventory, etc.
    can_view = sa.Column(sa.Boolean, default=False)
    can_create = sa.Column(sa.Boolean, default=False)
    can_edit = sa.Column(sa.Boolean, default=False)
    can_delete = sa.Column(sa.Boolean, default=False)
    can_approve = sa.Column(sa.Boolean, default=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())

class UserSession(Base):
    __tablename__ = 'user_sessions'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False, index=True)
    token = sa.Column(sa.String(500), unique=True, nullable=False, index=True)
    ip_address = sa.Column(sa.String(50))
    user_agent = sa.Column(sa.String(500))
    expires_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

class UserModuleAccess(Base):
    __tablename__ = 'user_module_access'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    module_key = sa.Column(sa.String(50), nullable=False)  # e.g. staff, sales, production
    is_granted = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())
    __table_args__ = (sa.UniqueConstraint('user_id', 'module_key', name='uq_user_module'),)


# ============ COMMUNICATION MODULE ============

class Notice(Base):
    __tablename__ = 'notices'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = sa.Column(sa.String(255), nullable=False)
    content = sa.Column(sa.Text, nullable=False)
    priority = sa.Column(sa.String(20), nullable=False, default='normal')  # urgent, high, normal, low
    category = sa.Column(sa.String(50), nullable=False, default='general')  # general, announcement, hr, policy, event, safety
    author = sa.Column(sa.String(255), nullable=False)
    author_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    pinned = sa.Column(sa.Boolean, default=False)
    is_active = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())


class ChatMessage(Base):
    __tablename__ = 'chat_messages'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    channel = sa.Column(sa.String(50), nullable=False, default='general', index=True)  # general, sales, production, hr, management
    sender = sa.Column(sa.String(255), nullable=False)
    sender_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    text = sa.Column(sa.Text, nullable=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class Letter(Base):
    __tablename__ = 'letters'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = sa.Column(sa.String(255), nullable=False)
    recipient = sa.Column(sa.String(255), nullable=True)
    body = sa.Column(sa.Text, nullable=False)
    author = sa.Column(sa.String(255), nullable=False)
    author_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())


class SOPTemplate(Base):
    __tablename__ = 'sop_templates'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sop_code = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    title = sa.Column(sa.String(255), nullable=False)
    sop_number = sa.Column(sa.String(64), nullable=False)
    version = sa.Column(sa.String(32), nullable=False)
    effective_date = sa.Column(sa.Date, nullable=False)
    document = sa.Column(sa.JSON, nullable=False)
    form_schema = sa.Column(sa.JSON, nullable=False)
    db_table_structure = sa.Column(sa.JSON, nullable=False)
    validation_rules = sa.Column(sa.JSON, nullable=False)
    is_active = sa.Column(sa.Boolean, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())


class SOPExecutionLog(Base):
    __tablename__ = 'sop_execution_logs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    template_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('sop_templates.id', ondelete='CASCADE'), nullable=False)
    sop_code = sa.Column(sa.String(64), nullable=False, index=True)
    operator_name = sa.Column(sa.String(255), nullable=False)
    supervisor_name = sa.Column(sa.String(255), nullable=False)
    executed_at = sa.Column(sa.TIMESTAMP(timezone=True), nullable=False)
    batch_number = sa.Column(sa.String(100), nullable=False, index=True)
    material_equipment_used = sa.Column(sa.JSON, nullable=False)
    checklist = sa.Column(sa.JSON, nullable=False)
    numeric_inputs = sa.Column(sa.JSON, nullable=False)
    operator_signature = sa.Column(sa.String(255), nullable=False)
    supervisor_signature = sa.Column(sa.String(255), nullable=False)
    comments = sa.Column(sa.Text)
    deviation = sa.Column(sa.Text)
    status = sa.Column(sa.String(32), nullable=False, default='submitted')
    approved_by = sa.Column(sa.String(255))
    approved_at = sa.Column(sa.TIMESTAMP(timezone=True))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())

    template = relationship("SOPTemplate")

class WarehouseTransfer(Base):
    __tablename__ = 'warehouse_transfers'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    transfer_number = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    from_warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False, index=True)
    to_warehouse_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('warehouses.id'), nullable=False, index=True)
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'), nullable=False, index=True)
    quantity = sa.Column(sa.Numeric(18,6), nullable=False)
    reason = sa.Column(sa.Text, nullable=False)  # e.g. restock sales, production surplus, customer demand
    status = sa.Column(sa.String(32), nullable=False, default='completed')  # completed, cancelled
    notes = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    # Relationships
    from_warehouse = relationship("Warehouse", foreign_keys=[from_warehouse_id])
    to_warehouse = relationship("Warehouse", foreign_keys=[to_warehouse_id])
    product = relationship("Product", foreign_keys=[product_id])

class CustomField(Base):
    __tablename__ = 'custom_fields'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    module = sa.Column(sa.String(100), nullable=False, index=True)  # products, customers, orders, etc.
    field_name = sa.Column(sa.String(100), nullable=False)
    field_label = sa.Column(sa.String(200), nullable=False)
    field_type = sa.Column(sa.String(50), nullable=False)  # text, number, date, dropdown, checkbox, etc.
    field_options = sa.Column(sa.Text)  # JSON string for dropdown options
    is_required = sa.Column(sa.Boolean, default=False)
    is_active = sa.Column(sa.Boolean, default=True)
    display_order = sa.Column(sa.Integer, default=0)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())


# ============ NETWORK & WIFI MANAGEMENT MODULE ============
# Centralized Wi-Fi authentication / captive portal system. Wi-Fi access is tied
# to existing employee accounts (User table) via RADIUS + captive portal — this
# module does NOT introduce a separate credential store.

class WifiSettings(Base):
    """Single-row configuration table for the company Wi-Fi / RADIUS environment.

    All passwords / secrets are stored AES-encrypted (see app.services.encryption)
    and are never returned to the client in plaintext.
    """
    __tablename__ = 'wifi_settings'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_ssid = sa.Column(sa.String(64))
    encrypted_company_password = sa.Column(sa.Text)            # AES encrypted
    guest_ssid = sa.Column(sa.String(64))
    encrypted_guest_password = sa.Column(sa.Text)             # AES encrypted
    # "Current WiFi Password" for BONNESANTE MEDICALS management (AES encrypted)
    encrypted_current_wifi_password = sa.Column(sa.Text)
    radius_server_ip = sa.Column(sa.String(45))               # IPv4/IPv6
    encrypted_radius_secret = sa.Column(sa.Text)              # AES encrypted
    captive_portal_url = sa.Column(sa.String(255))
    session_timeout = sa.Column(sa.Integer, default=60)        # minutes
    max_devices = sa.Column(sa.Integer, default=3)            # per employee
    bandwidth_limit = sa.Column(sa.Integer, default=0)        # Mbps per employee (0 = unlimited)
    guest_network_enabled = sa.Column(sa.Boolean, default=False)
    attendance_on_login = sa.Column(sa.Boolean, default=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), onupdate=func.now())


class WifiSession(Base):
    __tablename__ = 'wifi_sessions'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    device_mac = sa.Column(sa.String(64), index=True)
    device_name = sa.Column(sa.String(255))
    ip_address = sa.Column(sa.String(45))
    login_time = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now(), index=True)
    logout_time = sa.Column(sa.TIMESTAMP(timezone=True))
    session_status = sa.Column(sa.String(20), default='active', index=True)  # active, closed, expired
    data_used_mb = sa.Column(sa.Numeric(18, 2), default=0)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    employee = relationship("User", foreign_keys=[employee_id])


class WifiDevice(Base):
    __tablename__ = 'wifi_devices'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    device_name = sa.Column(sa.String(255))
    device_mac = sa.Column(sa.String(64), nullable=False, index=True)
    device_type = sa.Column(sa.String(50))  # phone, laptop, tablet, other
    last_connected = sa.Column(sa.TIMESTAMP(timezone=True))
    status = sa.Column(sa.String(20), default='active', index=True)  # active, blocked
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    __table_args__ = (sa.UniqueConstraint('employee_id', 'device_mac', name='uq_employee_device_mac'),)

    employee = relationship("User", foreign_keys=[employee_id])


class WifiAuthLog(Base):
    __tablename__ = 'wifi_auth_logs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    employee_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True, index=True)
    username = sa.Column(sa.String(255), index=True)
    ip_address = sa.Column(sa.String(45))
    device_mac = sa.Column(sa.String(64))
    authentication_result = sa.Column(sa.String(20), index=True)  # success, failure
    failure_reason = sa.Column(sa.String(255))
    timestamp = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now(), index=True)



# ============ ACCOUNTING: GENERAL LEDGER ============
# Double-entry bookkeeping. Every financial event in the ERP produces a
# balanced journal entry here; nothing writes account balances directly.

class Account(Base):
    """A line in the Chart of Accounts."""
    __tablename__ = 'gl_accounts'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(20), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    # ASSET | LIABILITY | EQUITY | INCOME | EXPENSE
    account_type = sa.Column(sa.String(20), nullable=False, index=True)
    # Which side increases this account: 'DEBIT' for assets/expenses,
    # 'CREDIT' for liabilities/equity/income. Stored rather than derived so
    # contra accounts can be modelled explicitly.
    normal_balance = sa.Column(sa.String(6), nullable=False)
    parent_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('gl_accounts.id'))
    description = sa.Column(sa.Text)
    is_active = sa.Column(sa.Boolean, default=True, nullable=False)
    # Postable accounts accept entries; headers only aggregate their children.
    is_postable = sa.Column(sa.Boolean, default=True, nullable=False)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class JournalEntry(Base):
    """A balanced set of debits and credits recording one business event."""
    __tablename__ = 'gl_journal_entries'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Monotonic insertion order for stable ledger sequencing (see migration).
    seq = sa.Column(sa.BigInteger, autoincrement=True)
    entry_number = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    entry_date = sa.Column(sa.Date, nullable=False, index=True)
    description = sa.Column(sa.Text, nullable=False)
    # What caused this entry, so a ledger line can be traced back to the
    # sale / production run / payment that produced it.
    source_module = sa.Column(sa.String(50), nullable=False, index=True)
    source_reference = sa.Column(sa.String(128), index=True)
    # DRAFT | POSTED | REVERSED. Posted entries are immutable.
    status = sa.Column(sa.String(16), nullable=False, default='POSTED', index=True)
    # A reversal points at what it reverses; corrections never edit history.
    reverses_entry_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('gl_journal_entries.id'))
    posted_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    lines = relationship("JournalLine", back_populates="entry",
                         cascade="all, delete-orphan")


class JournalLine(Base):
    """One debit or credit against one account."""
    __tablename__ = 'gl_journal_lines'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    entry_id = sa.Column(UUID(as_uuid=True),
                         sa.ForeignKey('gl_journal_entries.id', ondelete='CASCADE'),
                         nullable=False, index=True)
    account_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('gl_accounts.id'),
                           nullable=False, index=True)
    # Exactly one of these is non-zero; enforced by a CHECK constraint.
    debit = sa.Column(sa.Numeric(18, 2), nullable=False, default=0)
    credit = sa.Column(sa.Numeric(18, 2), nullable=False, default=0)
    description = sa.Column(sa.Text)
    cost_centre = sa.Column(sa.String(50), index=True)
    line_number = sa.Column(sa.Integer, nullable=False, default=0)

    entry = relationship("JournalEntry", back_populates="lines")


class AccountingPeriod(Base):
    """A financial period that can be locked against further posting."""
    __tablename__ = 'gl_periods'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = sa.Column(sa.String(50), unique=True, nullable=False)
    start_date = sa.Column(sa.Date, nullable=False)
    end_date = sa.Column(sa.Date, nullable=False)
    # OPEN | CLOSED. Closing prevents back-dated entries silently changing a
    # period that has already been reported.
    status = sa.Column(sa.String(16), nullable=False, default='OPEN', index=True)
    closed_at = sa.Column(sa.TIMESTAMP(timezone=True))
    closed_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


# ============ MAPD: MULTI-ACCOUNT PAYMENT DISTRIBUTION ============
# One customer payment covering several products, split automatically to each
# product's designated account. The configuration lives here; the engine that
# applies it is app.services.settlement.
#
# These classes exist so the rest of the app can query MAPD tables through the
# ORM. The engine itself uses explicit SQL, because a settlement is a set of
# ordered writes that an accountant needs to be able to read and check.


class BusinessUnit(Base):
    """A division whose products settle into its own account(s)."""
    __tablename__ = 'business_units'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    description = sa.Column(sa.Text)
    is_active = sa.Column(sa.Boolean, nullable=False, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class RevenueCenter(Base):
    """A reporting dimension below the business unit."""
    __tablename__ = 'revenue_centers'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    business_unit_id = sa.Column(UUID(as_uuid=True),
                                 sa.ForeignKey('business_units.id'))
    is_active = sa.Column(sa.Boolean, nullable=False, default=True)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class FinancialAccount(Base):
    """A destination money can be sent to.

    Not a GL account: this is the operational purse (a bank account, a wallet,
    a division's float). `gl_account_code` maps it onto the chart of accounts
    so the ledger stays the single accounting truth rather than becoming a
    second, disagreeing set of books.
    """
    __tablename__ = 'financial_accounts'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(32), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    # BANK | CASH | WALLET | VIRTUAL | OBLIGATION
    account_kind = sa.Column(sa.String(20), nullable=False, default='BANK')
    gl_account_code = sa.Column(sa.String(20),
                                sa.ForeignKey('gl_accounts.code'),
                                nullable=False)
    # OBLIGATION accounts only: the liability credited when the expense above
    # is debited.
    contra_gl_account_code = sa.Column(sa.String(20),
                                       sa.ForeignKey('gl_accounts.code'))
    bank_name = sa.Column(sa.String(255))
    # Encrypted at rest (app.services.encryption); never returned unmasked.
    account_number_enc = sa.Column(sa.Text)
    account_name = sa.Column(sa.String(255))
    currency = sa.Column(sa.String(3), nullable=False, default='NGN')
    business_unit_id = sa.Column(UUID(as_uuid=True),
                                 sa.ForeignKey('business_units.id'))
    # ACTIVE | SUSPENDED | CLOSED. A non-ACTIVE destination pauses the whole
    # settlement rather than allowing a partial allocation.
    status = sa.Column(sa.String(16), nullable=False, default='ACTIVE', index=True)
    description = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class ProductAccount(Base):
    """One product's financial configuration."""
    __tablename__ = 'product_accounts'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    product_id = sa.Column(UUID(as_uuid=True),
                           sa.ForeignKey('products.id', ondelete='CASCADE'),
                           unique=True, nullable=False)
    sales_account_code = sa.Column(sa.String(20), sa.ForeignKey('gl_accounts.code'))
    cost_account_code = sa.Column(sa.String(20), sa.ForeignKey('gl_accounts.code'))
    inventory_account_code = sa.Column(sa.String(20),
                                       sa.ForeignKey('gl_accounts.code'))
    tax_group = sa.Column(sa.String(32))
    business_unit_id = sa.Column(UUID(as_uuid=True),
                                 sa.ForeignKey('business_units.id'))
    revenue_center_id = sa.Column(UUID(as_uuid=True),
                                  sa.ForeignKey('revenue_centers.id'))
    settlement_priority = sa.Column(sa.Integer, nullable=False, default=100)
    # Used when no settlement rule matches: the product's whole share goes
    # here, so a newly registered product settles without a rule having to be
    # authored for it first.
    default_financial_account_id = sa.Column(
        UUID(as_uuid=True), sa.ForeignKey('financial_accounts.id'))
    notes = sa.Column(sa.Text)
    updated_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class SettlementRule(Base):
    """How one product's (or unit's) revenue is divided."""
    __tablename__ = 'settlement_rules'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code = sa.Column(sa.String(64), unique=True, nullable=False, index=True)
    name = sa.Column(sa.String(255), nullable=False)
    # PRODUCT | BUSINESS_UNIT | GLOBAL -- resolved most-specific first.
    scope = sa.Column(sa.String(20), nullable=False, default='PRODUCT')
    product_id = sa.Column(UUID(as_uuid=True),
                           sa.ForeignKey('products.id', ondelete='CASCADE'))
    business_unit_id = sa.Column(UUID(as_uuid=True),
                                 sa.ForeignKey('business_units.id'))
    # PERCENTAGE | FIXED | PER_UNIT
    basis = sa.Column(sa.String(20), nullable=False, default='PERCENTAGE')
    priority = sa.Column(sa.Integer, nullable=False, default=100)
    effective_from = sa.Column(sa.Date, nullable=False)
    effective_to = sa.Column(sa.Date)
    is_active = sa.Column(sa.Boolean, nullable=False, default=True)
    description = sa.Column(sa.Text)
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())
    updated_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    splits = relationship("SettlementRuleSplit", back_populates="rule",
                          cascade="all, delete-orphan")


class SettlementRuleSplit(Base):
    """One destination within a rule.

    CASH splits must account for the whole line -- money that arrived has to
    land somewhere. OBLIGATION splits are additional: owing a distributor 10%
    commission creates a liability, it does not reduce the cash banked.
    """
    __tablename__ = 'settlement_rule_splits'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    rule_id = sa.Column(UUID(as_uuid=True),
                        sa.ForeignKey('settlement_rules.id', ondelete='CASCADE'),
                        nullable=False, index=True)
    financial_account_id = sa.Column(UUID(as_uuid=True),
                                     sa.ForeignKey('financial_accounts.id'),
                                     nullable=False)
    allocation_type = sa.Column(sa.String(16), nullable=False, default='CASH')
    percentage = sa.Column(sa.Numeric(9, 6))
    fixed_amount = sa.Column(sa.Numeric(18, 2))
    rate_per_unit = sa.Column(sa.Numeric(18, 6))
    # Absorbs whatever the fixed / per-unit splits did not consume, so a rule
    # always allocates the line exactly.
    is_residual = sa.Column(sa.Boolean, nullable=False, default=False)
    sort_order = sa.Column(sa.Integer, nullable=False, default=0)
    description = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    rule = relationship("SettlementRule", back_populates="splits")


class Settlement(Base):
    """One payment's distribution. Immutable in its defining figures."""
    __tablename__ = 'settlements'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    settlement_reference = sa.Column(sa.String(64), unique=True, nullable=False,
                                     index=True)
    payment_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('payments.id'),
                           nullable=False, index=True)
    invoice_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('invoices.id'),
                           nullable=False, index=True)
    sales_order_id = sa.Column(UUID(as_uuid=True),
                               sa.ForeignKey('sales_orders.id'))
    gross_amount = sa.Column(sa.Numeric(18, 2), nullable=False)
    allocated_amount = sa.Column(sa.Numeric(18, 2), nullable=False, default=0)
    obligation_amount = sa.Column(sa.Numeric(18, 2), nullable=False, default=0)
    # PENDING | COMPLETED | FAILED | SKIPPED | REVERSED. A unique partial index
    # allows only one live (PENDING/COMPLETED/SKIPPED) row per payment, which
    # is what makes distribution idempotent under retries.
    status = sa.Column(sa.String(16), nullable=False, default='PENDING',
                       index=True)
    failure_reason = sa.Column(sa.Text)
    attempt_number = sa.Column(sa.Integer, nullable=False, default=1)
    payment_method = sa.Column(sa.String(50))
    source_gl_account_code = sa.Column(sa.String(20))
    journal_entry_id = sa.Column(UUID(as_uuid=True))
    distributed_at = sa.Column(sa.TIMESTAMP(timezone=True))
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    details = relationship("SettlementDetail", back_populates="settlement")


class SettlementDetail(Base):
    """Where one slice of one payment went.

    Append-only, enforced by a database trigger. This is the row an auditor
    reads to confirm a customer's money reached the account it was meant to;
    a table that can be edited afterwards proves nothing.
    """
    __tablename__ = 'settlement_details'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    settlement_id = sa.Column(UUID(as_uuid=True),
                              sa.ForeignKey('settlements.id'),
                              nullable=False, index=True)
    invoice_line_id = sa.Column(UUID(as_uuid=True),
                                sa.ForeignKey('invoice_lines.id'))
    product_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('products.id'))
    financial_account_id = sa.Column(UUID(as_uuid=True),
                                     sa.ForeignKey('financial_accounts.id'),
                                     nullable=False, index=True)
    rule_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('settlement_rules.id'))
    split_id = sa.Column(UUID(as_uuid=True),
                         sa.ForeignKey('settlement_rule_splits.id'))
    allocation_type = sa.Column(sa.String(16), nullable=False, default='CASH')
    basis = sa.Column(sa.String(20), nullable=False, default='PERCENTAGE')
    amount = sa.Column(sa.Numeric(18, 2), nullable=False)
    description = sa.Column(sa.Text)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())

    settlement = relationship("Settlement", back_populates="details")


class MapdRefund(Base):
    """A reversal of a distribution. Requires two administrators."""
    __tablename__ = 'mapd_refunds'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    refund_reference = sa.Column(sa.String(64), unique=True, nullable=False,
                                 index=True)
    settlement_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('settlements.id'),
                              nullable=False, index=True)
    payment_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('payments.id'))
    invoice_id = sa.Column(UUID(as_uuid=True), sa.ForeignKey('invoices.id'))
    amount = sa.Column(sa.Numeric(18, 2), nullable=False)
    is_full_reversal = sa.Column(sa.Boolean, nullable=False, default=True)
    reason = sa.Column(sa.Text, nullable=False)
    status = sa.Column(sa.String(16), nullable=False, default='COMPLETED')
    journal_entry_id = sa.Column(UUID(as_uuid=True))
    approved_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_by = sa.Column(UUID(as_uuid=True), sa.ForeignKey('users.id'))
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now())


class PaymentMethodRef(Base):
    """The payment sources the distribution engine accepts."""
    __tablename__ = 'payment_methods'
    code = sa.Column(sa.String(32), primary_key=True)
    name = sa.Column(sa.String(100), nullable=False)
    category = sa.Column(sa.String(20), nullable=False, default='OTHER')
    requires_reference = sa.Column(sa.Boolean, nullable=False, default=False)
    is_active = sa.Column(sa.Boolean, nullable=False, default=True)
    sort_order = sa.Column(sa.Integer, nullable=False, default=100)


class MapdAuditLog(Base):
    """Append-only trail of every distribution event.

    Separate from `audit_logs` on purpose: this one cannot be updated or
    deleted (a trigger rejects both), and it is scoped to money movement.
    """
    __tablename__ = 'mapd_audit_logs'
    id = sa.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_type = sa.Column(sa.String(50), nullable=False, index=True)
    entity_type = sa.Column(sa.String(50))
    entity_id = sa.Column(UUID(as_uuid=True))
    payment_id = sa.Column(UUID(as_uuid=True), index=True)
    settlement_id = sa.Column(UUID(as_uuid=True), index=True)
    actor_user_id = sa.Column(UUID(as_uuid=True))
    actor_label = sa.Column(sa.String(255))
    detail = sa.Column(JSONB)
    created_at = sa.Column(sa.TIMESTAMP(timezone=True), server_default=func.now(),
                           index=True)
