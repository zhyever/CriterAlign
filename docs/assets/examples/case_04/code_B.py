import streamlit as st
import pandas as pd
import matplotlib.pyplot as plt
from io import BytesIO

# Dummy data for testing
def generate_dummy_data():
    data = {
        "Product": ["Widget A", "Widget B", "Widget C", "Widget D", "Widget E"],
        "Category": ["Gadgets", "Gadgets", "Tools", "Tools", "Accessories"],
        "Quantity": [50, 10, 5, 2, 20],
        "Price": [20.0, 15.0, 50.0, 75.0, 10.0],
    }
    return pd.DataFrame(data)

# Function to calculate low-stock alerts
def calculate_low_stock(data, threshold=10):
    return data[data["Quantity"] < threshold]

# Function to calculate the total stock value
def calculate_total_stock_value(data):
    return (data["Quantity"] * data["Price"]).sum()

# Function to create a bar chart of stock levels by category
def plot_stock_levels(data):
    category_totals = data.groupby("Category")["Quantity"].sum()
    fig, ax = plt.subplots()
    category_totals.plot(kind="bar", color="skyblue", ax=ax)
    ax.set_title("Stock Levels by Category")
    ax.set_xlabel("Category")
    ax.set_ylabel("Total Quantity")
    st.pyplot(fig)

# Streamlit app
st.title("Product Inventory Management")

# File upload or dummy data
st.sidebar.title("Data Input")
use_dummy = st.sidebar.checkbox("Use Dummy Data")
uploaded_file = st.sidebar.file_uploader("Upload CSV", type=["csv"])

if use_dummy:
    inventory_data = generate_dummy_data()
    st.sidebar.success("Using dummy data")
elif uploaded_file:
    inventory_data = pd.read_csv(uploaded_file)
    st.sidebar.success("CSV loaded successfully")
else:
    inventory_data = None

if inventory_data is not None:
    st.subheader("Inventory Data (Editable)")
    # Editable table for modifying quantities and prices
    inventory_data = st.data_editor(
        inventory_data, num_rows="dynamic", key="inventory_editor"
    )

    # Metrics
    st.subheader("Metrics")
    low_stock_threshold = st.slider("Low Stock Alert Threshold", 1, 50, 10)
    low_stock_data = calculate_low_stock(inventory_data, threshold=low_stock_threshold)
    total_stock_value = calculate_total_stock_value(inventory_data)

    col1, col2 = st.columns(2)
    col1.metric("Low Stock Count", len(low_stock_data))
    col2.metric("Total Stock Value ($)", f"{total_stock_value:,.2f}")

    # Low stock alert table
    if not low_stock_data.empty:
        st.warning("Low Stock Products")
        st.dataframe(low_stock_data)

    # Bar chart: Stock levels by category
    st.subheader("Stock Levels by Category")
    plot_stock_levels(inventory_data)

    # Download updated inventory as CSV
    st.subheader("Export Updated Inventory")
    buffer = BytesIO()
    inventory_data.to_csv(buffer, index=False)
    buffer.seek(0)
    st.download_button(
        label="Download Updated Inventory CSV",
        data=buffer,
        file_name="updated_inventory.csv",
        mime="text/csv",
    )
else:
    st.info("Upload a CSV file or enable dummy data to proceed.")