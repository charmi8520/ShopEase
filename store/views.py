# Imports
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Avg, Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from .models import (
    Coupon, Order, Product, ProductVariant,
    Profile, Review, Wishlist
)


# Decimal Conversion
def _to_decimal(value, default='0.00'):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


# Get Product IDs From Cart
def _cart_product_ids(cart_data):
    product_ids = set()

    for key in cart_data.keys():
        try:
            if str(key).startswith('v_'):
                variant_id = int(str(key)[2:])
                variant = ProductVariant.objects.filter(
                    id=variant_id
                ).only('product_id').first()

                if variant:
                    product_ids.add(variant.product_id)
            else:
                product_ids.add(int(key))
        except (ValueError, TypeError):
            continue

    return list(product_ids)


# Get Cart Entries
def _cart_entries(cart_data):
    entries = []

    for key, raw_quantity in cart_data.items():
        try:
            quantity = int(raw_quantity)
        except (ValueError, TypeError):
            continue

        if quantity <= 0:
            continue

        if str(key).startswith('v_'):
            try:
                variant_id = int(str(key)[2:])
            except ValueError:
                continue

            variant = ProductVariant.objects.select_related(
                'product'
            ).filter(id=variant_id).first()

            if not variant:
                continue

            product = variant.product

            entries.append({
                'product': product,
                'variant': variant,
                'variant_id': variant.id,
                'cart_key': str(key),
                'cart_route_id': str(key),
                'color': variant.color,
                'size': variant.size,
                'stock': variant.stock,
                'quantity': quantity,
            })

        else:
            try:
                product_id = int(key)
            except (ValueError, TypeError):
                continue

            product = Product.objects.filter(id=product_id).first()

            if not product:
                continue

            if getattr(product, 'has_variants', False):
                continue

            entries.append({
                'product': product,
                'variant': None,
                'variant_id': None,
                'cart_key': str(key),
                'cart_route_id': str(key),
                'color': '',
                'size': '',
                'stock': product.stock,
                'quantity': quantity,
            })

    return entries


# Prepare Cart Items
def _prepare_cart_items(cart_data):
    cart_items = []
    total = Decimal('0.00')
    total_savings = Decimal('0.00')
    original_total = Decimal('0.00')

    for entry in _cart_entries(cart_data):
        product = entry['product']
        quantity = entry['quantity']
        stock = entry['stock']

        original_price = _to_decimal(product.price)
        discounted_price = _to_decimal(product.discounted_price)
        discount_amount = _to_decimal(product.discount_amount)

        subtotal = discounted_price * quantity
        savings = discount_amount * quantity

        stock_message = ''

        if stock <= 0:
            stock_message = 'Out of Stock'
        elif stock <= 3:
            stock_message = f'Only {stock} items left in stock'

        entry.update({
            'original_price': original_price,
            'discounted_price': discounted_price,
            'discount_amount': discount_amount,
            'savings': savings,
            'subtotal': subtotal,
            'stock_message': stock_message,
            'out_of_stock': stock <= 0,
        })

        cart_items.append(entry)

        total += subtotal
        total_savings += savings
        original_total += original_price * quantity

    return cart_items, total, total_savings, original_total


# Calculate Order Totals
def _compute_order_totals(order):
    original_total = Decimal('0.00')
    total_savings = Decimal('0.00')
    calculated_total = Decimal('0.00')

    if isinstance(order.items, list):
        for item in order.items:
            try:
                quantity = int(item.get('quantity', 1))
            except (ValueError, TypeError):
                quantity = 1

            original_price = _to_decimal(
                item.get('original_price') or item.get('price') or 0
            )
            savings = _to_decimal(item.get('savings') or 0)
            subtotal = _to_decimal(item.get('subtotal') or 0)

            original_total += original_price * quantity
            total_savings += savings
            calculated_total += subtotal

    return original_total, total_savings, calculated_total


# Save Product Variants
def _save_product_variants(product, request):

    if not product.has_variants:
        product.variants.all().delete()
        return

    def get_list(name):
        values = request.POST.getlist(name + '[]')
        return values if values else request.POST.getlist(name)

    ids = get_list('variant_id')
    colors = get_list('variant_color')
    sizes = get_list('variant_size')
    stocks = get_list('variant_stock')
    images = get_list('variant_image_url')

    rows = []
    kept_ids = set()
    seen_combinations = set()

    max_len = max(
        len(ids), len(colors), len(sizes),
        len(stocks), len(images), 0
    )

    for index in range(max_len):
        variant_id = ids[index].strip() if index < len(ids) else ''
        color = colors[index].strip() if index < len(colors) else ''
        size = sizes[index].strip() if index < len(sizes) else ''
        image_url = images[index].strip() if index < len(images) else ''
        raw_stock = stocks[index].strip() if index < len(stocks) else '0'

        if not color:
            continue

        combination = (color.casefold(), size.casefold())

        if combination in seen_combinations:
            raise forms.ValidationError(
                f'Duplicate variant: {color} - {size}'
            )

        seen_combinations.add(combination)

        try:
            stock = int(raw_stock or 0)
            if stock < 0:
                raise ValueError
        except (ValueError, TypeError):
            raise forms.ValidationError(
                f'Invalid stock for {color} - {size}.'
            )

        variant = None

        if variant_id:
            variant = product.variants.filter(
                id=variant_id
            ).first()

            if not variant:
                raise forms.ValidationError(
                    'Invalid product variant submitted.'
                )

            if variant.id in kept_ids:
                raise forms.ValidationError(
                    'The same variant was submitted more than once.'
                )

            kept_ids.add(variant.id)

        rows.append({
            'variant': variant,
            'color': color,
            'size': size,
            'stock': stock,
            'image_url': image_url,
        })

    product.variants.exclude(id__in=kept_ids).delete()

    for row in rows:
        variant = row['variant']

        if variant:
            variant.color = f'__tmp__{variant.id}'
            variant.save(update_fields=['color'])

    for row in rows:
        variant = row['variant']

        if variant:
            variant.color = row['color']
            variant.size = row['size']
            variant.stock = row['stock']
            variant.image_url = row['image_url']
            variant.save()
        else:
            ProductVariant.objects.create(
                product=product,
                color=row['color'],
                size=row['size'],
                stock=row['stock'],
                image_url=row['image_url'],
            )

    product.stock = sum(
        product.variants.values_list('stock', flat=True)
    )
    product.save(update_fields=['stock'])


# Product Form
class ProductForm(forms.ModelForm):

    class Meta:
        model = Product
        fields = [
            'name',
            'description',
            'price',
            'discount_percent',
            'category',
            'image_url',
            'stock',
            'has_variants',
        ]

        labels = {
            'discount_percent': 'Discount Percentage (%)',
            'has_variants': 'This product has color/size variants',
        }

        help_texts = {
            'discount_percent': 'Enter 0 for no offer, or 25 for 25% OFF.',
            'has_variants': 'Enable this for products with separate color/size stock.',
        }


# Coupon Form
class CouponForm(forms.ModelForm):

    class Meta:
        model = Coupon
        fields = [
            'code',
            'discount_percent',
            'minimum_order_amount',
            'expiry_date',
            'active',
        ]

        widgets = {
            'expiry_date': forms.DateInput(
                attrs={'type': 'date'}
            ),
        }

    def clean_code(self):
        return self.cleaned_data['code'].strip().upper()


# Get Coupon Discount
def get_coupon_discount(request, total):
    code = request.session.get('coupon_code')

    if not code:
        return None, Decimal('0.00')

    coupon = Coupon.objects.filter(
        code=code,
        active=True,
        expiry_date__gte=timezone.localdate(),
    ).first()

    if not coupon or total < coupon.minimum_order_amount:
        request.session.pop('coupon_code', None)
        return None, Decimal('0.00')

    discount = (
        total * coupon.discount_percent / Decimal('100')
    ).quantize(Decimal('0.01'))

    return coupon, discount


# Home Page
def home(request):
    query = request.GET.get('q', '').strip()
    selected_category = request.GET.get('category', '').strip()

    products = Product.objects.annotate(
        avg_rating=Avg('reviews__rating'),
        total_reviews=Count('reviews'),
    )

    if query:
        products = products.filter(
            Q(name__icontains=query)
            | Q(description__icontains=query)
            | Q(category__icontains=query)
        )

    if selected_category:
        products = products.filter(
            category__iexact=selected_category
        )

    categories = (
        Product.objects.exclude(category='')
        .exclude(category__isnull=True)
        .values_list('category', flat=True)
        .distinct()
    )

    coupons = Coupon.objects.filter(
        active=True,
        expiry_date__gte=timezone.localdate(),
    ).order_by('expiry_date')

    return render(request, 'store/home.html', {
        'products': products,
        'categories': categories,
        'query': query,
        'selected_category': selected_category,
        'coupons': coupons,
    })


# Product Details
def product_detail(request, id):
    product = get_object_or_404(
        Product.objects.prefetch_related('variants'),
        id=id,
    )

    reviews = (
        Review.objects.filter(product=product)
        .select_related('user')
        .order_by('-created_at')
    )

    rating_data = reviews.aggregate(
        average_rating=Avg('rating'),
        total_reviews=Count('id'),
    )

    total_reviews = rating_data['total_reviews'] or 0
    average_rating = rating_data['average_rating'] or 0

    star_counts = {
        row['rating']: row['count']
        for row in reviews.values('rating').annotate(count=Count('id'))
    }

    rating_distribution = []

    for star in [5, 4, 3, 2, 1]:
        count = star_counts.get(star, 0)

        percentage = (
            round((count / total_reviews) * 100, 1)
            if total_reviews else 0
        )

        rating_distribution.append({
            'star': star,
            'count': count,
            'percentage': percentage,
        })

    return render(request, 'store/product_detail.html', {
        'product': product,
        'variants': product.variants.all(),
        'reviews': reviews,
        'average_rating': average_rating,
        'total_reviews': total_reviews,
        'rating_distribution': rating_distribution,
    })
# Add Review
@login_required
def add_review(request, id):
    product = get_object_or_404(Product, id=id)

    if request.method == 'POST':
        rating = request.POST.get('rating')
        comment = request.POST.get('comment', '').strip()

        try:
            rating = int(rating)
        except (TypeError, ValueError):
            return redirect('product_detail', id=id)

        if 1 <= rating <= 5 and comment:
            Review.objects.update_or_create(
                user=request.user,
                product=product,
                defaults={
                    'rating': rating,
                    'comment': comment,
                },
            )

    return redirect('product_detail', id=id)


# Register
def register(request):
    if request.method == 'POST':
        username = (request.POST.get('username') or '').strip()
        email = (request.POST.get('email') or '').strip()
        password = request.POST.get('password') or ''
        confirm_password = request.POST.get('confirm_password') or ''

        if not username or not password:
            return render(request, 'store/register.html', {
                'error': 'Username and password are required!'
            })

        if User.objects.filter(username=username).exists():
            return render(request, 'store/register.html', {
                'error': 'Username already exists!'
            })

        if password != confirm_password:
            return render(request, 'store/register.html', {
                'error': 'Passwords do not match!'
            })

        User.objects.create_user(
            username=username,
            email=email,
            password=password,
        )

        return redirect('login')

    return render(request, 'store/register.html')


# User Login
def user_login(request):
    next_url = request.GET.get('next') or request.POST.get('next')

    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')

        user = authenticate(
            request,
            username=username,
            password=password
        )

        if user is not None:
            login(request, user)

            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)

            if user.is_staff:
                return redirect('admin_dashboard')

            return redirect('profile')

        return render(request, 'store/login.html', {
            'error': 'Invalid username or password!',
            'next': next_url,
        })

    return render(request, 'store/login.html', {
        'next': next_url,
    })

# Profile
@login_required
def profile(request):
    user_profile, _ = Profile.objects.get_or_create(
        user=request.user
    )

    return render(request, 'store/profile.html', {
        'user_profile': user_profile
    })


# Edit Profile
@login_required
def edit_profile(request):
    user_profile, _ = Profile.objects.get_or_create(
        user=request.user
    )

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        email = request.POST.get('email', '').strip()

        if (
            User.objects.exclude(id=request.user.id)
            .filter(username=username).exists()
        ):
            return render(request, 'store/edit_profile.html', {
                'user_profile': user_profile,
                'error': 'Username already exists!',
            })

        if not username or not email:
            return render(request, 'store/edit_profile.html', {
                'user_profile': user_profile,
                'error': 'Please fill all required details!',
            })

        request.user.username = username
        request.user.email = email
        request.user.save()

        user_profile.mobile = request.POST.get('mobile', '')
        user_profile.address = request.POST.get('address', '')
        user_profile.save()

        return redirect('profile')

    return render(request, 'store/edit_profile.html', {
        'user_profile': user_profile
    })


# User Logout
def user_logout(request):
    logout(request)
    return redirect('home')


# Add To Cart
def add_to_cart(request, product_id):
    product = get_object_or_404(Product, id=product_id)
    cart_data = request.session.get('cart', {})

    try:
        quantity = int(request.POST.get('quantity', 1))
    except (ValueError, TypeError):
        quantity = 1

    quantity = max(1, quantity)

    if getattr(product, 'has_variants', False):
        variant_id = request.POST.get('variant_id')

        variant = ProductVariant.objects.filter(
            id=variant_id,
            product=product,
        ).first()

        if not variant or variant.stock <= 0:
            return redirect('product_detail', id=product.id)

        key = f'v_{variant.id}'

        try:
            current_quantity = int(cart_data.get(key, 0))
        except (ValueError, TypeError):
            current_quantity = 0

        cart_data[key] = min(
            current_quantity + quantity,
            variant.stock
        )

    else:
        if product.stock <= 0:
            return redirect('product_detail', id=product.id)

        key = str(product.id)

        try:
            current_quantity = int(cart_data.get(key, 0))
        except (ValueError, TypeError):
            current_quantity = 0

        cart_data[key] = min(
            current_quantity + quantity,
            product.stock
        )

    request.session['cart'] = cart_data
    return redirect('cart')


# Cart
def cart(request):
    cart_data = request.session.get('cart', {})

    cart_items, total, total_savings, original_total = (
        _prepare_cart_items(cart_data)
    )

    return render(request, 'store/cart.html', {
        'cart_items': cart_items,
        'total': total,
        'total_savings': total_savings,
        'original_total': original_total,
    })


# Change Cart Quantity
def _change_cart_quantity(request, product_id, change):
    cart_data = request.session.get('cart', {})
    key = str(product_id)

    if key not in cart_data:
        return redirect('cart')

    try:
        current_quantity = int(cart_data[key])
    except (ValueError, TypeError):
        current_quantity = 0

    if change > 0:
        if key.startswith('v_'):
            try:
                variant_id = int(key[2:])
            except ValueError:
                variant_id = 0

            variant = ProductVariant.objects.filter(
                id=variant_id
            ).first()

            stock = variant.stock if variant else 0

        else:
            try:
                product = Product.objects.get(id=int(key))
                stock = product.stock
            except (ValueError, TypeError, Product.DoesNotExist):
                stock = 0

        if current_quantity < stock:
            cart_data[key] = current_quantity + 1

    else:
        current_quantity -= 1

        if current_quantity <= 0:
            cart_data.pop(key, None)
        else:
            cart_data[key] = current_quantity

    request.session['cart'] = cart_data
    return redirect('cart')


# Increase Quantity
def increase_quantity(request, product_id):
    return _change_cart_quantity(request, product_id, 1)


# Decrease Quantity
def decrease_quantity(request, product_id):
    return _change_cart_quantity(request, product_id, -1)


# Remove From Cart
def remove_from_cart(request, product_id):
    cart_data = request.session.get('cart', {})
    cart_data.pop(str(product_id), None)
    request.session['cart'] = cart_data
    return redirect('cart')
# Get Locked Order Stock
def _get_locked_order_stock(items):
    product_ids = {
        item.get('product_id')
        for item in items
        if item.get('product_id') is not None
    }

    variant_ids = {
        item.get('variant_id')
        for item in items
        if item.get('variant_id') is not None
    }

    products = Product.objects.select_for_update().filter(
        id__in=product_ids
    )

    variants = ProductVariant.objects.select_for_update().filter(
        id__in=variant_ids
    )

    return (
        {product.id: product for product in products},
        {variant.id: variant for variant in variants},
    )


# Check Order Stock
def _check_order_stock(items, product_map, variant_map):
    errors = []

    for item in items:
        try:
            quantity = int(item.get('quantity', 1))
        except (ValueError, TypeError):
            quantity = 1

        product = product_map.get(item.get('product_id'))

        if not product:
            errors.append(
                f"{item.get('name', 'Product')} is no longer available."
            )
            continue

        variant_id = item.get('variant_id')

        if variant_id is not None:
            variant = variant_map.get(variant_id)

            if not variant or variant.product_id != product.id:
                errors.append(
                    f"{item.get('name', 'Product')}: "
                    f"Selected variant is unavailable."
                )
            elif variant.stock < quantity:
                errors.append(
                    f"{item.get('name', 'Product')} "
                    f"({item.get('color', '')} {item.get('size', '')}): "
                    f"Only {variant.stock} items are available."
                )

        elif product.stock < quantity:
            errors.append(
                f"{product.name}: Only {product.stock} items are available."
            )

    return errors


# Deduct Order Stock
def _deduct_order_stock(items, product_map, variant_map):
    affected_products = set()

    for item in items:
        quantity = int(item.get('quantity', 1))
        product = product_map[item['product_id']]
        variant_id = item.get('variant_id')

        if variant_id is not None:
            variant = variant_map[variant_id]
            variant.stock -= quantity
            variant.save(update_fields=['stock'])
            affected_products.add(product.id)

        else:
            product.stock -= quantity
            product.save(update_fields=['stock'])

    for product_id in affected_products:
        product = product_map[product_id]

        product.stock = sum(
            product.variants.values_list('stock', flat=True)
        )

        product.save(update_fields=['stock'])


# Checkout
@login_required
def checkout(request):
    cart_data = request.session.get('cart', {})

    cart_items, total, total_savings, original_total = (
        _prepare_cart_items(cart_data)
    )

    if not cart_items:
        return redirect('cart')

    items = []

    for entry in cart_items:
        product = entry['product']
        variant = entry['variant']
        quantity = entry['quantity']

        if entry['stock'] < quantity:
            entry['stock_message'] = (
                'Out of Stock'
                if entry['stock'] <= 0
                else f'Only {entry["stock"]} items available'
            )

        items.append({
            'product_id': product.id,
            'variant_id': variant.id if variant else None,
            'name': product.name,
            'color': variant.color if variant else '',
            'size': variant.size if variant else '',
            'price': str(entry['discounted_price']),
            'original_price': str(entry['original_price']),
            'discounted_price': str(entry['discounted_price']),
            'discount_percent': str(product.discount_percent),
            'discount_amount': str(entry['discount_amount']),
            'savings': str(entry['savings']),
            'quantity': quantity,
            'subtotal': str(entry['subtotal']),
        })

    eligible_coupons = Coupon.objects.filter(
        active=True,
        expiry_date__gte=timezone.localdate(),
        minimum_order_amount__lte=total,
    )

    coupon, coupon_discount = get_coupon_discount(request, total)
    final_total = total - coupon_discount

    context = {
        'cart_items': cart_items,
        'total': total,
        'total_savings': total_savings,
        'original_total': original_total,
        'coupon': coupon,
        'coupon_discount': coupon_discount,
        'final_total': final_total,
        'eligible_coupons': eligible_coupons,
    }

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'apply_coupon':
            code = request.POST.get(
                'coupon_code', ''
            ).strip().upper()

            selected_coupon = Coupon.objects.filter(
                code=code,
                active=True,
                expiry_date__gte=timezone.localdate(),
            ).first()

            if not selected_coupon:
                context['coupon_error'] = (
                    'Invalid or expired coupon code.'
                )
            elif total < selected_coupon.minimum_order_amount:
                context['coupon_error'] = (
                    f'Minimum order amount is ₹'
                    f'{selected_coupon.minimum_order_amount}.'
                )
            else:
                request.session['coupon_code'] = selected_coupon.code
                return redirect('checkout')

            return render(request, 'store/checkout.html', context)

        if action == 'remove_coupon':
            request.session.pop('coupon_code', None)
            return redirect('checkout')

        name = request.POST.get('name', '').strip()
        mobile = request.POST.get('mobile', '').strip()
        address = request.POST.get('address', '').strip()
        payment_method = request.POST.get('payment_method')

        latitude_raw = request.POST.get('latitude', '').strip()
        longitude_raw = request.POST.get('longitude', '').strip()

        if not name or not mobile or not address:
            context['error'] = 'Please fill all details.'
            return render(request, 'store/checkout.html', context)

        if not mobile.isdigit() or len(mobile) < 10:
            context['error'] = 'Please enter a valid mobile number.'
            return render(request, 'store/checkout.html', context)

        if payment_method not in ['COD', 'ONLINE']:
            context['error'] = 'Please select a valid payment method.'
            return render(request, 'store/checkout.html', context)

        try:
            latitude = float(latitude_raw)
            longitude = float(longitude_raw)

            if not (
                -90 <= latitude <= 90
                and -180 <= longitude <= 180
            ):
                raise ValueError

        except (ValueError, TypeError):
            context['error'] = (
                'Please select a valid delivery location on the map.'
            )
            return render(request, 'store/checkout.html', context)

        coupon, coupon_discount = get_coupon_discount(request, total)
        final_total = total - coupon_discount
        coupon_code = coupon.code if coupon else ''

        order_data = {
            'user': (
                request.user
                if request.user.is_authenticated else None
            ),
            'customer_name': name,
            'mobile': mobile,
            'address': address,
            'latitude': latitude,
            'longitude': longitude,
            'items': items,
            'total': final_total,
            'coupon_code': coupon_code,
            'coupon_discount': coupon_discount,
        }

        stock_errors = []

        with transaction.atomic():
            product_map, variant_map = _get_locked_order_stock(items)

            stock_errors = _check_order_stock(
                items, product_map, variant_map
            )

            if not stock_errors:
                if payment_method == 'COD':
                    _deduct_order_stock(
                        items, product_map, variant_map
                    )

                    order = Order.objects.create(
                        **order_data,
                        stock_deducted=True,
                        payment_method='COD',
                        payment_status='PENDING',
                        order_status='CONFIRMED',
                    )
                else:
                    order = Order.objects.create(
                        **order_data,
                        payment_method='ONLINE',
                        payment_status='PENDING',
                        order_status='PENDING',
                    )

        if stock_errors:
            context['error'] = ' '.join(stock_errors)
            return render(request, 'store/checkout.html', context)

        if payment_method == 'COD':
            request.session['cart'] = {}
            request.session.pop('coupon_code', None)

            return render(
                request,
                'store/order_success.html',
                {
                    'order': order,
                    'original_total': original_total,
                    'total_savings': total_savings,
                },
            )

        request.session['pending_order_id'] = order.id
        return redirect('demo_payment')

    return render(request, 'store/checkout.html', context)


# Demo Payment
@login_required
def demo_payment(request):
    order_id = request.session.get('pending_order_id')

    if not order_id:
        return redirect('cart')

    order = get_object_or_404(Order, id=order_id)

    if (
        order.user
        and request.user.is_authenticated
        and order.user != request.user
    ):
        return redirect('home')

    original_total, total_savings, _ = _compute_order_totals(order)

    if order.payment_status == 'PAID':
        request.session.pop('pending_order_id', None)

        return render(request, 'store/order_success.html', {
            'order': order,
            'original_total': original_total,
            'total_savings': total_savings,
        })

    if order.payment_status == 'FAILED':
        request.session.pop('pending_order_id', None)
        return redirect('home')

    if request.method == 'POST':
        payment_action = request.POST.get('payment_action')

        if payment_action == 'cancel':
            request.session.pop('pending_order_id', None)
            return redirect('home')

        if payment_action == 'success':
            stock_errors = []

            with transaction.atomic():
                order = get_object_or_404(
                    Order.objects.select_for_update(),
                    id=order_id,
                )

                if order.payment_status == 'PAID':
                    pass

                elif order.stock_deducted:
                    stock_errors.append(
                        'Stock has already been deducted for this order.'
                    )

                else:
                    items = (
                        order.items
                        if isinstance(order.items, list) else []
                    )

                    product_map, variant_map = _get_locked_order_stock(
                        items
                    )

                    stock_errors = _check_order_stock(
                        items, product_map, variant_map
                    )

                    if not stock_errors:
                        _deduct_order_stock(
                            items, product_map, variant_map
                        )

                        order.payment_status = 'PAID'
                        order.order_status = 'CONFIRMED'
                        order.stock_deducted = True

                        order.save(update_fields=[
                            'payment_status',
                            'order_status',
                            'stock_deducted',
                        ])

            if stock_errors:
                return render(
                    request,
                    'store/demo_payment.html',
                    {
                        'order': order,
                        'stock_error': ' '.join(stock_errors),
                    },
                )

            request.session['cart'] = {}
            request.session.pop('pending_order_id', None)
            request.session.pop('coupon_code', None)

            order.refresh_from_db()

            return render(
                request,
                'store/order_success.html',
                {
                    'order': order,
                    'original_total': original_total,
                    'total_savings': total_savings,
                },
            )

    return render(
        request,
        'store/demo_payment.html',
        {'order': order},
    )
# My Orders
@login_required
def order_history(request):
    orders = Order.objects.filter(
        user=request.user
    ).order_by('-order_date')

    for order in orders:
        original_total, total_savings, _ = _compute_order_totals(order)

        order.original_total = original_total
        order.total_savings = total_savings
        order.display_total = order.total

    return render(
        request,
        'store/order_history.html',
        {'orders': orders},
    )


# Track Order
@login_required
def track_order(request, order_id):
    order = get_object_or_404(
        Order,
        id=order_id,
        user=request.user,
    )

    return render(
        request,
        'store/track_order.html',
        {'order': order},
    )


# Delivery Location Page
@login_required
def delivery_location_page(request, order_id):
    if not request.user.is_staff:
        return redirect('home')

    order = get_object_or_404(Order, id=order_id)

    if order.order_status != 'OUT_FOR_DELIVERY':
        return redirect('admin_orders')

    return render(
        request,
        'store/delivery_location.html',
        {
            'order': order,
            'can_share': True,
        },
    )


# Update Delivery Location
@login_required
@require_POST
def update_delivery_location(request, order_id):
    if not request.user.is_staff:
        return JsonResponse(
            {'success': False, 'message': 'Permission denied'},
            status=403,
        )

    order = get_object_or_404(Order, id=order_id)

    if order.order_status != 'OUT_FOR_DELIVERY':
        return JsonResponse(
            {
                'success': False,
                'message': 'Order is not out for delivery',
            },
            status=400,
        )

    try:
        latitude = float(request.POST.get('latitude'))
        longitude = float(request.POST.get('longitude'))

        if not (
            -90 <= latitude <= 90
            and -180 <= longitude <= 180
        ):
            raise ValueError

        order.delivery_latitude = latitude
        order.delivery_longitude = longitude

        order.save(update_fields=[
            'delivery_latitude',
            'delivery_longitude',
        ])

        return JsonResponse({
            'success': True,
            'message': 'Location updated successfully',
        })

    except (TypeError, ValueError):
        return JsonResponse(
            {'success': False, 'message': 'Invalid location'},
            status=400,
        )


# Get Delivery Location
@login_required
@require_GET
def get_delivery_location(request, order_id):
    order = get_object_or_404(
        Order,
        id=order_id,
        user=request.user,
    )

    available = (
        order.delivery_latitude is not None
        and order.delivery_longitude is not None
        and order.order_status == 'OUT_FOR_DELIVERY'
    )

    return JsonResponse({
        'available': available,
        'latitude': order.delivery_latitude,
        'longitude': order.delivery_longitude,
        'order_status': order.order_status,
    })


# Add To Wishlist
@login_required
def add_to_wishlist(request, product_id):
    product = get_object_or_404(Product, id=product_id)

    Wishlist.objects.get_or_create(
        user=request.user,
        product=product,
    )

    referer = request.META.get('HTTP_REFERER')

    if referer and url_has_allowed_host_and_scheme(
        url=referer,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(referer)

    return redirect('home')


# My Wishlist
@login_required
def wishlist(request):
    wishlist_items = Wishlist.objects.filter(
        user=request.user
    ).select_related('product')

    return render(
        request,
        'store/wishlist.html',
        {'wishlist_items': wishlist_items},
    )


# Remove From Wishlist
@login_required
def remove_from_wishlist(request, product_id):
    if request.method == 'POST':
        Wishlist.objects.filter(
            user=request.user,
            product_id=product_id,
        ).delete()

    return redirect('wishlist')


# Admin Dashboard
@login_required
def admin_dashboard(request):
    if not request.user.is_staff:
        return redirect('home')

    total_products = Product.objects.count()
    total_orders = Order.objects.count()
    total_users = User.objects.count()

    total_sales = (
        Order.objects.aggregate(total=Sum('total'))['total'] or 0
    )

    paid_revenue = (
        Order.objects.filter(payment_status='PAID')
        .aggregate(total=Sum('total'))['total'] or 0
    )

    return render(
        request,
        'store/admin_dashboard.html',
        {
            'total_products': total_products,
            'total_orders': total_orders,
            'total_users': total_users,
            'total_sales': total_sales,
            'paid_revenue': paid_revenue,
        },
    )


# Admin Manage Reviews
@login_required
def admin_manage_reviews(request):
    if not request.user.is_staff:
        return redirect('home')

    reviews = Review.objects.select_related(
        'user', 'product'
    ).order_by('-created_at')

    return render(
        request,
        'store/admin_reviews.html',
        {'reviews': reviews},
    )


# Delete Review
@login_required
def delete_review(request, review_id):
    if not request.user.is_staff:
        return redirect('home')

    if request.method == 'POST':
        review = get_object_or_404(Review, id=review_id)
        review.delete()

    return redirect('admin_manage_reviews')


# Admin Orders
@login_required
def admin_orders(request):
    if not request.user.is_staff:
        return redirect('home')

    orders = Order.objects.all().order_by('-order_date')

    for order in orders:
        original_total, total_savings, calculated_total = (
            _compute_order_totals(order)
        )

        order.original_total = original_total
        order.total_savings = total_savings
        order.display_total = (
            order.total if order.total else calculated_total
        )

    return render(
        request,
        'store/admin_orders.html',
        {
            'orders': orders,
            'order_statuses': Order.ORDER_STATUSES,
        },
    )


# Update Order Status
@login_required
@require_POST
def update_order_status(request, order_id):
    if not request.user.is_staff:
        return redirect('home')

    order = get_object_or_404(Order, id=order_id)

    new_status = request.POST.get('order_status')
    delivery_date = request.POST.get(
        'expected_delivery_date', ''
    ).strip()

    valid_statuses = [
        status[0] for status in Order.ORDER_STATUSES
    ]

    if new_status not in valid_statuses:
        return redirect('admin_orders')

    order.order_status = new_status

    if delivery_date:
        try:
            parsed_date = datetime.strptime(
                delivery_date, '%Y-%m-%d'
            ).date()

            if parsed_date < timezone.localdate():
                return redirect('admin_orders')

            order.expected_delivery_date = parsed_date

        except ValueError:
            return redirect('admin_orders')

    else:
        order.expected_delivery_date = None

    order.save()
    return redirect('admin_orders')


# Admin Products
@login_required
def admin_products(request):
    if not request.user.is_staff:
        return redirect('home')

    products = (
        Product.objects
        .prefetch_related('variants')
        .annotate(total_variant_stock=Sum('variants__stock'))
        .order_by('-id')
    )

    return render(
        request,
        'store/admin_products.html',
        {'products': products},
    )


# Admin Users
@login_required
def admin_users(request):
    if not request.user.is_staff:
        return redirect('home')

    users = User.objects.all().order_by('-date_joined')

    return render(
        request,
        'store/admin_users.html',
        {'users': users},
    )


# Toggle User Status
@login_required
@require_POST
def toggle_user_status(request, user_id):
    if not request.user.is_staff:
        return redirect('home')

    target_user = get_object_or_404(User, id=user_id)

    if target_user.id != request.user.id:
        target_user.is_active = not target_user.is_active
        target_user.save(update_fields=['is_active'])

    return redirect('admin_users')


# Add Product
@login_required
def add_product(request):
    if not request.user.is_staff:
        return redirect('home')

    if request.method == 'POST':
        form = ProductForm(request.POST)

        if form.is_valid():
            try:
                with transaction.atomic():
                    product = form.save()
                    _save_product_variants(product, request)

                return redirect('admin_products')

            except forms.ValidationError as error:
                form.add_error(None, error)

    else:
        form = ProductForm()

    return render(
        request,
        'store/product_form.html',
        {
            'form': form,
            'title': 'Add New Product',
            'button_text': 'Add Product',
            'variants': [],
        },
    )


# Edit Product
@login_required
def edit_product(request, product_id):
    if not request.user.is_staff:
        return redirect('home')

    product = get_object_or_404(
        Product.objects.prefetch_related('variants'),
        id=product_id,
    )

    if request.method == 'POST':
        form = ProductForm(request.POST, instance=product)

        if form.is_valid():
            try:
                with transaction.atomic():
                    product = form.save()
                    _save_product_variants(product, request)

                return redirect('admin_products')

            except forms.ValidationError as error:
                form.add_error(None, error)

    else:
        form = ProductForm(instance=product)

    return render(
        request,
        'store/product_form.html',
        {
            'form': form,
            'title': 'Edit Product',
            'button_text': 'Save Changes',
            'product': product,
            'variants': product.variants.all(),
        },
    )


# Delete Product
@login_required
@require_POST
def delete_product(request, product_id):
    if not request.user.is_staff:
        return redirect('home')

    product = get_object_or_404(Product, id=product_id)
    product.delete()

    return redirect('admin_products')


# Admin Coupons
@login_required
def admin_coupons(request):
    if not request.user.is_staff:
        return redirect('home')

    coupons = Coupon.objects.all().order_by('-created_at')

    return render(
        request,
        'store/admin_coupons.html',
        {'coupons': coupons},
    )


# Add Coupon
@login_required
def add_coupon(request):
    if not request.user.is_staff:
        return redirect('home')

    if request.method == 'POST':
        form = CouponForm(request.POST)

        if form.is_valid():
            form.save()
            return redirect('admin_coupons')

    else:
        form = CouponForm()

    return render(
        request,
        'store/coupon_form.html',
        {
            'form': form,
            'title': 'Add Coupon',
            'button_text': 'Add Coupon',
        },
    )


# Edit Coupon
@login_required
def edit_coupon(request, coupon_id):
    if not request.user.is_staff:
        return redirect('home')

    coupon = get_object_or_404(Coupon, id=coupon_id)

    if request.method == 'POST':
        form = CouponForm(request.POST, instance=coupon)

        if form.is_valid():
            form.save()
            return redirect('admin_coupons')

    else:
        form = CouponForm(instance=coupon)

    return render(
        request,
        'store/coupon_form.html',
        {
            'form': form,
            'title': 'Edit Coupon',
            'button_text': 'Save Changes',
        },
    )


# Delete Coupon
@login_required
@require_POST
def delete_coupon(request, coupon_id):
    if not request.user.is_staff:
        return redirect('home')

    coupon = get_object_or_404(Coupon, id=coupon_id)
    coupon.delete()

    return redirect('admin_coupons')