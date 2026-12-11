from django.urls import path
from . import views

urlpatterns = [

    # Home
    path('', views.home, name='home'),

    # Admin Dashboard
    path(
        'admin-dashboard/',
        views.admin_dashboard,
        name='admin_dashboard'
    ),

    # Admin Manage Reviews
    path(
        'admin-reviews/',
        views.admin_manage_reviews,
        name='admin_manage_reviews'
    ),

    # Admin Delete Review
    path(
        'delete-review/<int:review_id>/',
        views.delete_review,
        name='delete_review'
    ),

    # Admin Orders
    path(
        'admin-orders/',
        views.admin_orders,
        name='admin_orders'
    ),

    path(
        'update-order-status/<int:order_id>/',
        views.update_order_status,
        name='update_order_status'
    ),

    # Delivery Person Live Location
    path(
        'delivery-location/<int:order_id>/',
        views.delivery_location_page,
        name='delivery_location_page'
    ),

    path(
        'update-delivery-location/<int:order_id>/',
        views.update_delivery_location,
        name='update_delivery_location'
    ),

    # Customer Live Location API
    path(
        'get-delivery-location/<int:order_id>/',
        views.get_delivery_location,
        name='get_delivery_location'
    ),

    # Admin Products
    path(
        'admin-products/',
        views.admin_products,
        name='admin_products'
    ),

    path(
        'add-product/',
        views.add_product,
        name='add_product'
    ),

    path(
        'edit-product/<int:product_id>/',
        views.edit_product,
        name='edit_product'
    ),

    path(
        'delete-product/<int:product_id>/',
        views.delete_product,
        name='delete_product'
    ),

    # Admin Users
    path(
        'admin-users/',
        views.admin_users,
        name='admin_users'
    ),

    path(
        'toggle-user-status/<int:user_id>/',
        views.toggle_user_status,
        name='toggle_user_status'
    ),

    # Admin Coupons
    path(
        'admin-coupons/',
        views.admin_coupons,
        name='admin_coupons'
    ),

    path(
        'add-coupon/',
        views.add_coupon,
        name='add_coupon'
    ),

    path(
        'edit-coupon/<int:coupon_id>/',
        views.edit_coupon,
        name='edit_coupon'
    ),

    path(
        'delete-coupon/<int:coupon_id>/',
        views.delete_coupon,
        name='delete_coupon'
    ),

    # User Account
    path('register/', views.register, name='register'),
    path('login/', views.user_login, name='login'),
    path('logout/', views.user_logout, name='logout'),
    path('profile/', views.profile, name='profile'),
    path('edit-profile/', views.edit_profile, name='edit_profile'),
    path('my-orders/', views.order_history, name='order_history'),

    # Customer Order Tracking
    path(
        'track-order/<int:order_id>/',
        views.track_order,
        name='track_order'
    ),

    # Product Details
    path(
        'product/<int:id>/',
        views.product_detail,
        name='product_detail'
    ),

    # Product Reviews
    path(
        'add-review/<int:id>/',
        views.add_review,
        name='add_review'
    ),

    # Shopping Cart
    path(
        'add-to-cart/<int:product_id>/',
        views.add_to_cart,
        name='add_to_cart'
    ),

    path('cart/', views.cart, name='cart'),

    # Cart Quantity and Remove
    # String converter supports normal product IDs and v_variantID keys.
    path(
        'increase/<str:product_id>/',
        views.increase_quantity,
        name='increase_quantity'
    ),

    path(
        'decrease/<str:product_id>/',
        views.decrease_quantity,
        name='decrease_quantity'
    ),

    path(
        'remove/<str:product_id>/',
        views.remove_from_cart,
        name='remove_from_cart'
    ),

    # Checkout and Payment
    path('checkout/', views.checkout, name='checkout'),
    path('demo-payment/', views.demo_payment, name='demo_payment'),

    # Wishlist
    path('wishlist/', views.wishlist, name='wishlist'),

    path(
        'add-to-wishlist/<int:product_id>/',
        views.add_to_wishlist,
        name='add_to_wishlist'
    ),

    path(
        'remove-from-wishlist/<int:product_id>/',
        views.remove_from_wishlist,
        name='remove_from_wishlist'
    ),
]