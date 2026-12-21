import axios from "./libraries/axios.js";

const api = axios.create({
    baseURL: "http://localhost:8000",
    withCredentials: true
});

export default api;