import streamlit as st
import pandas as pd
import numpy as np

# Create dummy data for testing
np.random.seed(0)
dummy_data = {
    "Product": ["Product " + str(i) for i in range(1, 11)],
    "Category": np.random.choice(["Electronics", "Fashion", "Home Goods"], size=10),
    "Quantity": np.random.randint(1, 100, size=10),
    "Price": np.random.uniform(10, 100, size=10)
}
dummy_df = pd.DataFrame(dummy_data)

# Function to load data
def load_data(file=None):
    if file is None:
        return dummy_df
    else:
        return pd.read_csv(file)

# Function to calculate metrics
def calculate_metrics(df):
    low_stock = df[df["Quantity"] < 10]
    total_stock_value = (df["Quantity"] * df["Price"]).sum()
    return low_stock, total_stock_value

# Function to create bar chart
def create_bar_chart(df):
    category_counts = df["Category"].value_counts()
    return category_counts

# Main app
def main():
    st.title("Product Inventory App")
    st.write("This app processes a CSV of product inventory, providing metrics, charts, and an editable table interface.")

    # Load data
    uploaded_file = st.file_uploader("Choose a CSV file", type=["csv"])
    if uploaded_file is not None:
        df = pd.read_csv(uploaded_file)
    else:
        df = load_data()

    # Display data
    st.subheader("Inventory Data")
    st.write(df)

    # Calculate metrics
    low_stock, total_stock_value = calculate_metrics(df)

    # Display metrics
    st.subheader("Metrics")
    st.write("Low-Stock Alerts:")
    st.write(low_stock)
    st.write("Total Stock Value: $", round(total_stock_value, 2))

    # Create bar chart
    category_counts = create_bar_chart(df)

    # Display bar chart
    st.subheader("Stock Levels by Category")
    st.bar_chart(category_counts)

    # Editable table interface
    st.subheader("Editable Table Interface")
    if 'df' not in st.session_state:
        st.session_state.df = df

    edited_df = st.session_state.df

    for index, row in edited_df.iterrows():
        with st.expander(row["Product"]):
            col1, col2, col3 = st.columns(3)
            with col1:
                edited_df.loc[index, "Category"] = st.selectbox("Category", ["Electronics", "Fashion", "Home Goods"], key=f"category_{index}", index=["Electronics", "Fashion", "Home Goods"].index(row["Category"]))
            with col2:
                edited_df.loc[index, "Quantity"] = st.number_input("Quantity", min_value=0, value=row["Quantity"], key=f"quantity_{index}")
            with col3:
                edited_df.loc[index, "Price"] = st.number_input("Price", min_value=0.0, value=row["Price"], step=0.01, key=f"price_{index}")

    st.write(edited_df)

    # Download updated inventory
    @st.cache
    def convert_df(edited_df):
        return edited_df.to_csv().encode('utf-8')

    csv = convert_df(edited_df)

    st.download_button(
        label="Download Updated Inventory",
        data=csv,
        file_name='updated_inventory.csv',
        mime='text/csv',
    )

if __name__ == "__main__":
    main()